import glob
from html import escape as html_escape
import json
import os
import re
import shutil
from datetime import datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# tema fixo mesmo sem o .streamlit/config.toml (a pasta oculta às vezes não sobe pelo site do GitHub)
for _k, _v in {"theme.base": "light", "theme.primaryColor": "#2a78d6", "theme.backgroundColor": "#f2f4f9",
               "theme.secondaryBackgroundColor": "#ffffff", "theme.textColor": "#1f1f1e", "client.toolbarMode": "minimal"}.items():
    try:
        if st.get_option(_k) != _v:
            st._config.set_option(_k, _v)
    except Exception:
        pass

os.chdir(os.path.dirname(os.path.abspath(__file__)))
import tv  # noqa: E402
import diario  # noqa: E402
from streamlit.errors import StreamlitAPIException  # noqa: E402
import concorrencia  # noqa: E402  (concorrência: planilha, leitura e dados fictícios)
import futebol  # noqa: E402  (futebol: Série A e Seleção, no formato do BI de partidas)
try:                                           # jornalismo: minuto a minuto, matérias e perfil do público
    import jornalismo_tv as JOR  # noqa: E402
except ImportError:
    JOR = None
try:                                           # bandeiras e cores dos times (só visual): sem o arquivo, o painel segue
    import identidade_times  # noqa: E402
except ImportError:
    identidade_times = None
try:                                           # registro de uso (página "Uso dos painéis"): sem o arquivo, o painel segue
    import painel_uso as uso  # noqa: E402  (nome único: "uso" pode existir no servidor)
except ImportError:
    uso = None
try:                                           # PIPECO com a TESS AI (no lugar do Gemini, quando configurada)
    import ia_tess  # noqa: E402
except ImportError:
    ia_tess = None
try:                                           # alertas automáticos: sem o arquivo, o painel segue
    import painel_alertas as alertas  # noqa: E402  (nome único: "alertas" pode existir no servidor)
except ImportError:
    alertas = None

# arquivos de entregas diferentes misturados quebram o painel de jeitos difíceis de entender: aqui o painel confere a
# versão de cada módulo e avisa no topo qual arquivo precisa ser atualizado
VERSAO_PAINEL = "16/12/2026 · demonstração · período por calendário na aba Programas; aviso de versões com botão de fechar"
VERSAO_MODULOS = "29/11/2026"


def _usa(evento, detalhe=""):
    """Registro de uso (anônimo). Nunca atrapalha o painel."""
    if uso is None:
        return
    try:
        u = usuario_atual()
        uso.registrar(banco, "tv", getattr(u, "email", None), evento, detalhe, demo=MODO_DEMO)
    except Exception:
        pass


def _modulos_desatualizados():
    mods = {"chat.py": chat, "futebol.py": futebol, "concorrencia.py": concorrencia, "banco.py": banco,
            "identidade_times.py": identidade_times, "painel_uso.py": uso, "painel_alertas.py": alertas}
    import os as _os
    return [f"{n} ({getattr(m, 'VERSAO_MODULO', 'versão antiga') if m is not None else 'ausente'}"
            + (f", lido de {_os.path.relpath(getattr(m, '__file__', '') or '?')}" if m is not None else "") + ")"
            for n, m in mods.items() if m is None or getattr(m, "VERSAO_MODULO", None) != VERSAO_MODULOS]
import chat  # noqa: E402  (assistente do painel: fase 1, respostas prontas)
import banco  # noqa: E402  (banco de dados da empresa, opcional: sem conexão configurada, lê os arquivos de dados/)


# ============================================================ modo de demonstração
def _modo_demo():
    """Demonstração com dados fictícios quando: Secrets tem modo = "demo", a variável PAINEL_MODO=demo está definida,
    ou existe o arquivo MODO_DEMO na pasta do app. O mesmo código serve ao painel real e à demonstração."""
    try:
        if str(st.secrets.get("modo", "")).lower() == "demo":
            return True
    except Exception:
        pass
    return os.environ.get("PAINEL_MODO", "").lower() == "demo" or os.path.exists("MODO_DEMO")


MODO_DEMO = _modo_demo()
if MODO_DEMO:
    # os dados fictícios são gerados na hora numa pasta própria (fora do Git) e o painel passa a trabalhar nela:
    # nada de dado real é lido, nada é gravado no banco nem no GitHub
    _pasta_demo = os.path.join(os.getcwd(), "demo_runtime")
    if not os.path.exists(os.path.join(_pasta_demo, "dados", "rodadas_diarias")):
        import demo_dados
        demo_dados.gera(_pasta_demo)
    os.chdir(_pasta_demo)


def _banco_ativo():
    """Banco de dados em uso: conexão configurada e fora do modo demonstração."""
    return banco.ativo() and not MODO_DEMO


# ============================================================ login corporativo, permissão e auditoria (biblioteca labs_streamlit da TI)
from labs_streamlit import Usuario, auditar, obter_usuario, pode_fazer  # noqa: E402

# permissão que libera as gravações, como vem no cabeçalho X-Forwarded-Modulos do gateway (padrão do Labs: "atualizar");
# quem não a tem só consulta
MODULO_PERMISSAO = "atualizar"


# só na demonstração: perfis simulados para testar o login e as permissões sem o gateway do Labs
PERFIS_DEMO = {
    "Pode atualizar": Usuario(email="ana.pesquisa@redebahia.com.br", nome="Ana Pesquisa (simulação)", id="demo-1",
                              modulos=frozenset({"acesso", "atualizar"})),
    "Só consulta": Usuario(email="joao.jornalismo@redebahia.com.br", nome="João Jornalismo (simulação)", id="demo-2",
                           modulos=frozenset({"acesso"})),
    "Sem login": None,
}


def usuario_atual():
    """Usuário autenticado pelo gateway corporativo (cabeçalhos X-Forwarded-*). Fora do Labs, LABS_DEV_USER_EMAIL."""
    if MODO_DEMO:
        return PERFIS_DEMO.get(st.session_state.get("perfil_demo") or "Pode atualizar")
    try:
        cab = dict(st.context.headers)
    except Exception:
        cab = {}
    u = obter_usuario(cab)
    if u is not None:          # cabeçalhos HTTP chegam como Latin-1: "JoÃ£o" (UTF-8 lido errado) volta a ser "João"
        import dataclasses
        u = dataclasses.replace(u, nome=_texto_utf8(u.nome), email=_texto_utf8(u.email))
    return u


def _texto_utf8(t):
    try:
        return t.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError, AttributeError):
        return t


def pode_gravar():
    """Só grava quem tem a permissão "atualizar" (ou '*'). Na demonstração, vale o perfil simulado escolhido na tela."""
    return pode_fazer(usuario_atual(), MODULO_PERMISSAO)


def registra(acao, resultado="sucesso", **kw):
    """Registra a gravação no journal de auditoria do Labs (fora do Labs, sem AUDIT_APP, não faz nada)."""
    if MODO_DEMO:
        return None
    try:
        return auditar(acao, usuario_atual(), resultado=resultado, modulo=MODULO_PERMISSAO, **kw)
    except Exception:
        return None


def _sem_permissao(acao):
    registra(acao, resultado="negado", recurso_tipo="painel", erro_codigo="sem_permissao_atualizar")
    st.session_state["msg_erro"] = "Seu perfil permite apenas consulta."

_PROFUNDIDADE = {"n": 0}


def protegido(acao, recurso_tipo, detalhe=None):
    """Envolve uma função que grava: confere a permissão antes e registra a gravação na auditoria depois
    (uma vez só, mesmo quando uma gravação chama outra). `detalhe(*a, **k)` pode devolver outra ação/recurso
    conforme o que está sendo gravado (ex.: rodada.upload com o nome do arquivo)."""
    def deco(func):
        def envolta(*a, **k):
            info = dict(acao=acao, recurso_tipo=recurso_tipo, recurso_id=None, recurso_rotulo=None)
            if detalhe:
                try:
                    info.update(detalhe(*a, **k) or {})
                except Exception:
                    pass
            if _PROFUNDIDADE["n"] == 0 and not pode_gravar():
                _sem_permissao(info["acao"])
                return None
            _PROFUNDIDADE["n"] += 1
            try:
                saida = func(*a, **k)
            except Exception as ex:
                if _PROFUNDIDADE["n"] == 1:
                    registra(info["acao"], resultado="erro", recurso_tipo=info["recurso_tipo"], recurso_id=info["recurso_id"],
                             erro_codigo=ex.__class__.__name__)
                raise
            finally:
                _PROFUNDIDADE["n"] -= 1
            if _PROFUNDIDADE["n"] == 0:
                rot = info["recurso_rotulo"] or next((str(x) for x in list(a) + list(k.values()) if isinstance(x, str)), None)
                registra(info["acao"], recurso_tipo=info["recurso_tipo"], recurso_id=info["recurso_id"], recurso_rotulo=rot)
            return saida
        envolta.__name__ = func.__name__
        envolta.__doc__ = func.__doc__
        return envolta
    return deco

st.set_page_config(page_title="Painel de Audiência · TV", page_icon="📺", layout="wide", initial_sidebar_state="collapsed")

# ============================================================ identidade visual (a mesma do painel de rádio)
# modo claro / escuro: botão do cabeçalho (o link guarda ?tema=escuro e o navegador lembra a escolha)
if "tema_escuro" not in st.session_state:
    st.session_state["tema_escuro"] = st.query_params.get("tema") == "escuro"
ESCURO = bool(st.session_state["tema_escuro"])


def _troca_tema():
    novo = not st.session_state.get("tema_escuro", False)
    st.session_state["tema_escuro"] = novo
    st.query_params["tema"] = "escuro" if novo else "claro"


AZUL, LARANJA = "#2a78d6", "#eb6834"
if ESCURO:
    FUNDO, CARTAO, BORDA, BORDA_IN, CAMPO, LINHA, REALCE = "#0b1120", "#131c31", "#22304d", "#2b3a5c", "#18223a", "#1c2740", "#1a2a4a"
    TOPO, AVISO_BG, AVISO_BD = "#001564", "#2e2610", "#5c4a1a"
    SOBE, DESCE = "#4cd08a", "#ff7a6b"
    TINTA, TINTA2, CINZA, CINZA_CLARO, GRADE, EIXO = "#e8edf7", "#aab6cf", "#7f8aa3", "#3a4664", "#1f2a42", "#2e3b58"
    SEQ = [[0, "#142038"], [.15, "#1b3563"], [.35, "#23508f"], [.55, "#2f6fc0"], [.75, "#5a98e6"], [1, "#a9cdf7"]]
else:
    FUNDO, CARTAO, BORDA, BORDA_IN, CAMPO, LINHA, REALCE = "#f2f4f9", "#ffffff", "#e3e7f0", "#d6d4d1", "#fafaf9", "#f0efec", "#f7f9fd"
    TOPO, AVISO_BG, AVISO_BD = "#001564", "#fff8e6", "#f3dca0"
    SOBE, DESCE = "#0a7a0a", "#b42318"
    TINTA, TINTA2, CINZA, CINZA_CLARO, GRADE, EIXO = "#1f1f1e", "#52514e", "#8a8984", "#c9c8c3", "#ecebe8", "#d6d4d1"
    SEQ = [[0, "#eef5fd"], [.15, "#cde2fb"], [.35, "#86b6ef"], [.55, "#3987e5"], [.75, "#1c5cab"], [1, "#0d366b"]]
SOMBRA, SOMBRA2 = (".35", ".5") if ESCURO else (".06", ".10")
FONTE_TXT = "Inter, Segoe UI, Helvetica Neue, Arial, sans-serif"
# semáforo da meta 100% (mesmas cores da apresentação)
VERDE, AMARELO, VERMELHO = "#008300", "#eda100", "#e34948"          # mesma paleta do painel de rádio
COR_SEM = {"Provável": VERDE, "Indefinido": AMARELO, "Improvável": VERMELHO, "–": CINZA}
COR_SEM_CLARO = ({"Provável": "#173a2a", "Indefinido": "#3d3214", "Improvável": "#45201f", "–": "#1c2740"} if ESCURO else
                 {"Provável": "#d9f2e6", "Indefinido": "#fdf0cc", "Improvável": "#fbdcdc", "–": "#f0efec"})
COR_MET = {"Audiência": AZUL, "Share": LARANJA}
COR_PROG = {"6h às 24h": "#1f3a68", "7h às 24h": "#5b7fc4", "Jornal da Manhã": "#2a78d6", "Bahia Meio Dia": "#eb6834", "Globo Esporte": "#1baf7a",
            "BATV": "#7030a0", "Bom Dia Sábado": "#eda100", "Conexão Bahia": "#e87ba4", "Panela de Bairro": "#c0504d",
            "Mosaico Baiano": "#008080", "Bahia Rural": "#7b4a12"}
if ESCURO:      # tons escuros demais para o fundo escuro: mesma família, mais claros
    COR_PROG.update({"6h às 24h": "#7b9ad8", "7h às 24h": "#9fb7e6", "BATV": "#9b5fd0", "Bahia Rural": "#c48a4a",
                     "Mosaico Baiano": "#2bb3b3"})
def _vivo(hexcor):
    """Versão mais viva da cor para o fundo escuro: mais clara (luminosidade ≥ 58%) e mais saturada, sem virar neon."""
    import colorsys
    r, g, b = [int(hexcor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = min(max(l, .58), .72) if not (.42 <= h <= .53) else min(max(l, .46), .6)   # verde-água/ciano: menos claro
    s = max(s, min(.88, s * 1.2 + .05)) if s > .08 else s
    return "#%02x%02x%02x" % tuple(round(x * 255) for x in colorsys.hls_to_rgb(h, l, s))


if ESCURO:      # no fundo escuro, todas as séries ficam mais vivas
    COR_PROG = {p_: _vivo(c) for p_, c in COR_PROG.items()}
    AZUL, LARANJA = _vivo(AZUL), _vivo(LARANJA)
    COR_MET = {"Audiência": AZUL, "Share": LARANJA}
MESES = tv.MESES

st.markdown(f"""<style>
html, body, [class*="css"], .stApp {{font-family:{FONTE_TXT};}}
.stApp {{background:{FUNDO};}}
header[data-testid="stHeader"] {{background:transparent; height:0;}}
.block-container {{padding:0 1.6rem 2rem; max-width:1500px;}}
[data-testid="stSidebar"], [data-testid="collapsedControl"] {{display:none;}}
.bi-top {{background:{TOPO}; color:#fff; margin:0 -1.6rem 0; padding:14px 1.6rem 12px; display:flex;
          align-items:center; justify-content:space-between; border-bottom:3px solid {AZUL};}}
.bi-top h1 {{font-size:1.15rem; font-weight:600; margin:0; padding:0; color:#fff; letter-spacing:.2px;}}
.bi-top .sub {{font-size:.78rem; color:#c9d3e6; margin-top:2px;}}
[data-testid="stElementContainer"]:has(style), [data-testid="stElementContainer"]:has(iframe[height="1"]),
[data-testid="stElementContainer"]:has(iframe[data-testid="stIFrame"]) {{display:none;}}
.bi-top .meta {{font-size:.74rem; color:#c9d3e6; text-align:right; line-height:1.5;}}
.bi-top .meta b {{color:#fff; font-weight:600;}}
.stTabs [data-baseweb="tab-list"] {{gap:0; background:{CARTAO}; margin:0 -1.6rem 14px; padding:0 1.6rem; border-bottom:1px solid {BORDA};}}
.stTabs [data-baseweb="tab"] {{height:42px; padding:0 18px; font-size:.86rem; color:{TINTA2}; border-radius:0;}}
.stTabs [aria-selected="true"] {{color:{TINTA}; font-weight:600;}}
.stTabs [data-baseweb="tab-highlight"] {{background:{AZUL}; height:3px;}}
.stTabs [data-baseweb="tab-border"] {{display:none;}}
[class*="st-key-card"] {{background:{CARTAO}; border:1px solid {BORDA} !important; border-radius:4px !important;
    box-shadow:0 1px 2px rgba(0,0,0,.06); transition:box-shadow .15s; padding:12px 14px 6px !important;}}
[class*="st-key-card"]:hover {{box-shadow:0 4px 12px rgba(0,0,0,.10);}}
[data-testid="stToolbar"], [data-testid="stDecoration"] {{display:none !important;}}
.vt {{font-size:.88rem; font-weight:600; color:{TINTA}; margin:0 0 1px;}}
.vs {{font-size:.74rem; color:{CINZA}; margin:0 0 4px;}}
[data-testid="stWidgetLabel"] p {{font-size:.74rem !important; font-weight:600; color:{TINTA2}; text-transform:uppercase; letter-spacing:.5px;}}
.kpis {{display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px; margin:2px 0 12px;}}
.kpi {{background:{CARTAO}; border:1px solid {BORDA}; border-radius:4px; padding:10px 14px 9px; border-top:3px solid var(--c);
       box-shadow:0 1px 2px rgba(0,0,0,.06);}}
.kpi .t {{font-size:.7rem; text-transform:uppercase; letter-spacing:.5px; color:{TINTA2}; font-weight:600; line-height:1.35;}}
.kpi .v {{font-size:1.65rem; font-weight:600; color:{TINTA}; line-height:1.25; margin-top:2px; font-variant-numeric:tabular-nums;}}
.kpi .d {{font-size:.74rem; color:{CINZA}; line-height:1.4;}}
.kpi .up {{color:{SOBE}; font-weight:600;}} .kpi .down {{color:{DESCE}; font-weight:600;}}
.kpi .up, .kpi .down {{display:inline-block; padding:0 7px; border-radius:999px; line-height:1.55; white-space:nowrap;}}
.kpi .up {{background:color-mix(in srgb, {SOBE} 14%, transparent);}}
.kpi .down {{background:color-mix(in srgb, {DESCE} 14%, transparent);}}
.kpi .spark {{display:block; width:100%; height:30px; margin:4px 0 2px;}}
/* resumo em frases (como no rádio) */
ul.resumo {{margin:6px 0 4px; padding:0; list-style:none; display:grid; gap:7px;}}
ul.resumo li {{display:flex; gap:10px; align-items:flex-start; font-size:.86rem; color:{TINTA2}; line-height:1.55;
    animation:subir .45s cubic-bezier(.2,.7,.2,1) backwards;}}
ul.resumo li:nth-child(2) {{animation-delay:.06s;}} ul.resumo li:nth-child(3) {{animation-delay:.12s;}}
ul.resumo li:nth-child(4) {{animation-delay:.18s;}} ul.resumo li:nth-child(5) {{animation-delay:.24s;}}
ul.resumo li b {{color:{TINTA};}}
ul.resumo .ic {{flex:none; width:22px; height:22px; border-radius:7px; display:grid; place-items:center; font-size:.72rem; font-weight:700;}}
ul.resumo .ic.sobe {{background:color-mix(in srgb, {SOBE} 16%, transparent); color:{SOBE};}}
ul.resumo .ic.desce {{background:color-mix(in srgb, {DESCE} 16%, transparent); color:{DESCE};}}
ul.resumo .ic.neutro {{background:color-mix(in srgb, #2a78d6 14%, transparent); color:#2a78d6;}}
.med {{display:inline-grid; place-items:center; min-width:26px; height:20px; padding:0 4px; border-radius:999px; font-size:.7rem;
    font-weight:700; color:#fff;}}
.med.m1 {{background:linear-gradient(135deg,#f5c542,#d79a00);}}
.med.m2 {{background:linear-gradient(135deg,#c9ced8,#8f97a6);}}
.med.m3 {{background:linear-gradient(135deg,#e3a27a,#b06a3b);}}
/* tabelas no padrão do painel */
table.rk td.vazio {{color:{CINZA};}}
/* rodapé com a marca */
.st-key-notas [data-testid="stVerticalBlock"] {{gap:.25rem !important;}}
.rodape-marca {{display:flex; align-items:center; gap:12px; margin:10px 0 6px; padding:10px 14px; border-radius:12px;
    background:linear-gradient(110deg, #001564, #0b3fae); color:#b9c6ea; font-size:.72rem; line-height:1.5;}}
.rodape-marca img {{height:30px; width:auto;}}
.rodape-marca b {{color:#fff;}}
.painel {{display:grid; grid-template-columns:repeat(auto-fill, minmax(250px, 1fr)); gap:10px;}}
.pg {{background:#f4f6fa; border-radius:6px; padding:9px 10px 10px;}}
.pg .n {{font-size:.82rem; font-weight:600; color:{TINTA}; margin:0 0 6px;}}
.pg .n span {{font-weight:400; color:{CINZA}; font-size:.72rem;}}
.pg .par {{display:grid; grid-template-columns:1fr 1fr; gap:6px;}}
.pg .c {{border-radius:5px; color:#fff; text-align:center; padding:6px 4px 6px;}}
.pg .c .m {{font-size:.7rem; opacity:.9;}} .pg .c .p {{font-size:1.25rem; font-weight:600; line-height:1.2;}}
.pg .c .x {{font-size:.68rem; opacity:.92;}}
.rk {{width:100%; border-collapse:collapse; font-size:.8rem; font-variant-numeric:tabular-nums;}}
.rk th {{text-align:left; font-size:.68rem; text-transform:uppercase; letter-spacing:.5px; color:{TINTA2};
         font-weight:600; padding:4px 6px; border-bottom:1px solid {BORDA}; vertical-align:bottom;}}
.rk td {{padding:6px 6px; border-bottom:1px solid {LINHA}; color:{TINTA}; white-space:nowrap;}}
.rk td.n, .rk th.n {{text-align:right;}} .rk tr:hover td {{background:{REALCE};}}
.rk td.s {{font-weight:600; text-align:right;}}
.xf {{font-size:.78rem; color:{TINTA2}; background:{CARTAO}; border:1px dashed {AZUL}; border-radius:4px; padding:6px 10px; margin-bottom:10px;}}
.xf b {{color:{AZUL};}}
.aviso {{font-size:.8rem; color:{TINTA2}; background:{AVISO_BG}; border:1px solid {AVISO_BD}; border-radius:4px; padding:7px 11px; margin-bottom:10px;}}
.leitura {{font-size:.8rem; color:{TINTA2}; background:#f4f6fa; border-left:3px solid {TOPO}; border-radius:4px; padding:8px 12px; margin:4px 0 10px;}}
.leitura b {{color:{TINTA};}}
.rodape {{font-size:.72rem; color:{CINZA}; margin-top:6px; line-height:1.5;}}
[data-testid="stMarkdownContainer"] {{margin-bottom:0 !important;}}
[data-testid="stMarkdownContainer"] > p:last-child {{margin-bottom:0 !important;}}
.vs {{line-height:1.45;}}
.st-key-notas [data-testid="stExpander"] details {{border:0; background:transparent;}}
.st-key-notas [data-testid="stExpander"] summary {{padding:4px 0; font-size:.74rem; color:{CINZA};}}
.st-key-notas [data-testid="stExpander"] summary p {{font-size:.74rem; color:{CINZA};}}
.st-key-notas [data-testid="stExpanderDetails"] {{font-size:.82rem; color:{TINTA2};}}
/* ---------- aba de projeções ---------- */
@property --pv {{ syntax:'<number>'; inherits:false; initial-value:0; }}
@keyframes enche {{ from {{ --pv:0; }} }}
@keyframes barra {{ from {{ width:0; }} }}
.secao {{display:flex; align-items:center; gap:12px; margin:18px 0 10px; animation:subir .5s cubic-bezier(.2,.7,.2,1) backwards;}}
.secao .num {{width:30px; height:30px; border-radius:9px; display:grid; place-items:center; font-weight:700; font-size:.9rem;
    color:#fff; background:linear-gradient(135deg,#2a78d6,#7b5cff); box-shadow:0 6px 16px rgba(42,120,214,.30); flex:none;}}
.secao .st {{font-size:1.02rem; font-weight:700; color:{TINTA}; letter-spacing:.1px;}}
.secao .ss {{font-size:.76rem; color:{CINZA};}}
.secao .linha {{flex:1; height:1px; background:linear-gradient(90deg, rgba(42,120,214,.45), transparent); margin-left:6px;}}
.hero {{display:grid; grid-template-columns:repeat(auto-fit, minmax(330px, 1fr)); gap:12px; margin:2px 0 14px;}}
.gcard {{display:flex; gap:18px; align-items:center; background:{CARTAO}; border:1px solid {BORDA}; border-radius:16px; padding:16px 18px;
    box-shadow:0 1px 2px rgba(16,24,64,.05), 0 10px 26px rgba(16,24,64,.07); position:relative; overflow:hidden;
    animation:subir .55s cubic-bezier(.2,.7,.2,1) backwards; transition:transform .25s, box-shadow .25s;}}
.gcard:hover {{transform:translateY(-3px); box-shadow:0 4px 10px rgba(16,24,64,.08), 0 18px 36px rgba(16,24,64,.12);}}
.gcard::before {{content:""; position:absolute; inset:0 auto 0 0; width:4px; background:var(--c);}}
.anel {{position:relative; --pv:var(--p); width:118px; height:118px; border-radius:50%; flex:none; display:grid; place-items:center;
    background:conic-gradient(var(--c) calc(var(--pv) * 1%), {LINHA} 0); animation:enche 1.4s cubic-bezier(.2,.8,.2,1) backwards;
    box-shadow:0 0 0 6px color-mix(in srgb, var(--c) 10%, transparent);}}
[class*="st-key-ficha_"], [class*="st-key-diario_"] {{animation:subir .5s cubic-bezier(.2,.7,.2,1) backwards;}}
.anel {{transition:box-shadow .4s;}}
.anel::after {{content:""; position:absolute; inset:-6px; border-radius:50%; pointer-events:none;
    background:conic-gradient(from 0deg, transparent 0 82%, color-mix(in srgb, var(--c) 55%, transparent) 92%, transparent 100%);
    animation:gira 1.4s cubic-bezier(.2,.8,.2,1) both; opacity:0;}}
@keyframes gira {{ 0% {{transform:rotate(-90deg); opacity:.9;}} 85% {{opacity:.6;}} 100% {{transform:rotate(270deg); opacity:0;}} }}
.anel .meio {{width:90px; height:90px; border-radius:50%; background:{CARTAO}; display:grid; place-items:center; text-align:center;}}
.anel .gv {{font-size:1.35rem; font-weight:800; color:{TINTA}; line-height:1; font-variant-numeric:tabular-nums;}}
.anel .gl {{font-size:.6rem; color:{CINZA}; margin-top:3px; line-height:1.2; text-transform:uppercase; letter-spacing:.4px;}}
.gtxt {{font-size:.78rem; color:{TINTA2}; line-height:1.55; min-width:0;}}
.gtxt .gk {{font-size:.72rem; font-weight:700; text-transform:uppercase; letter-spacing:.5px; color:{TINTA2};}}
.gtxt .gf {{font-size:1.05rem; color:{TINTA}; margin:2px 0;}}
.gtxt .gf b {{font-size:1.35rem;}}
.chip {{display:inline-block; padding:2px 10px; border-radius:999px; font-size:.7rem; font-weight:700; color:#fff; background:var(--c);
    margin-right:6px;}}
.resumo .seg {{display:flex; height:14px; border-radius:999px; overflow:hidden; margin:10px 0 12px; background:{LINHA};}}
.resumo .seg i {{display:block; height:100%; animation:barra 1.1s cubic-bezier(.2,.8,.2,1) backwards;}}
.resumo .gnum {{display:flex; gap:16px; align-items:baseline; flex-wrap:wrap;}}
.resumo .gnum div {{font-size:.74rem; color:{TINTA2};}}
.resumo .gnum b {{font-size:1.6rem; font-weight:800; margin-right:4px; font-variant-numeric:tabular-nums;}}
.resumo .lst {{font-size:.74rem; color:{TINTA2}; line-height:1.55; margin-top:4px;}}
.resumo .lst span {{font-weight:700;}}
.pg .c .bar {{height:5px; border-radius:999px; background:rgba(255,255,255,.28); margin:5px 8px 3px; overflow:hidden; position:relative;}}
.pg .c .bar::after {{content:""; position:absolute; top:-1px; bottom:-1px; left:86.96%; width:2px; background:rgba(0,0,0,.35);}}
.pg .c .bar i {{display:block; height:100%; background:#fff; border-radius:999px; animation:barra 1s cubic-bezier(.2,.8,.2,1) backwards;}}
.st-key-p2_prog [data-testid="stButtonGroup"] button {{border-radius:999px;}}
.stTabs .stTabs [role="tablist"] {{margin:0 0 12px !important; padding:0 !important; background:transparent !important;
    backdrop-filter:none; border-bottom:1px solid {BORDA} !important;}}
.stTabs .stTabs [role="tab"] {{height:38px; font-size:.82rem;}}
.st-key-p2_ordem_txt, .st-key-p1_ordem_txt {{position:absolute !important; left:-9999px; height:0; overflow:hidden;}}
@media (max-width:700px) {{ .bi-top {{flex-direction:column; align-items:flex-start; gap:6px;}} .bi-top .meta {{text-align:left;}} }}
</style>""", unsafe_allow_html=True)


LOGO_B64 = "iVBORw0KGgoAAAANSUhEUgAAAJ4AAAB4CAYAAAADmEvkAAAg+0lEQVR42u1dabhdRZVdde97LwkhhDAICQEBARFlNvApQUBlNo0aISpiFGxUcGgFjTaDaBBBhgY/xAYFRRFQQcEooAjSICA0IIMKKM0kQQSZBELeffee1T+yS1Z2qs499+U9SOTU973vTefUqVu1zh7W3rULqFvlRjKQbNYzUbfRAljDvm9J8nqS55DcQ/7fJBnqmarbSAOvz77vx8XblSR3GEkAmhStQVy3xSTehiSfI9kiOWTgK0ieQnKiXdMfAdQL2PQ5AuJakta23D+l3nkGuCH5Ism7SO4k1zdGwm4k2ajtyH8REA3zvqZ9fx3JQZJtk3Yd+5328+H+nh763pnk7SR/T/LMCOSo7mvp9y8iwXpVhwKQEw1oLQNfYZKvbX+fR3Ky2ocVbciLuWS7jOS02otejiWcLdyU1KL3Aj6SK5L8kwEuSj4KAEnyXpLTo93n7LeQUePfsv4WGKjbAvC5JAfUjlwaCV63F9cr/SzJp0n+huQBJMeJId+o4lFKX28VW69wUqpl3xeS/KA+I+W5Sp8zXZ+F9dWxv19D8tUefHVb9oH3VQeQ20nu1av0k/6OE4B58HXkb8eUqcoIRJJjSd7jJGnH2ZGPRg6xBt+yD7xom21pi9gSqUSS3ye5RlUjXmzEfpLXiZRiAnzx7z8kuUIO4ALmDyfsx8I9oyD5odrpWD6ciQi+S2Rh1SF4kOTbnS2XVb3S33oknxDJpJJP1WVUlVNS0kqe2UfyRgc+bW0Z82GixmvwLeNSbysBXccBg+ax9ldRvdLnDAFKOwEWlVb3kHytgk8I5NjfNOEIiy6SdG4t+ZYfW+9rCSO+LYt5DckNyhZUwBL7PMzuHXTqMeV0PCoeb19mjHPcPSpFOzbeaPcdVYNvGaZUYkSB5MpGdxTiMXq1qEZ8s0TlKh3ygwxYUpJqgaj2gYxZ8BMBMxMqXMd7cO1wLNvg83SIN+ILt9CHKmgzXFzDwDmW5E0OfN7mo/NYZ3vJZ/01SE6yKIZ3LHyf8X8ze+Um6zZCJHGPKvf4BPi8OiPJ74g91uxi761L8iEHsJTqVWl7sFeVwvmtS/LhEs+Z4tg8Q/J1ZeOs28iDr9EDDxcl1ADJ3ybsPQVGlFxXiUfal+k3gvP1pko7DnxlqveIBNEcwbyNEd8p8KkUJck/kJxQlRCv29JRJRNV8lSZbFnUV5F8MgESBUtUvX8muWVF8M0UadrJAI/OqTlaJF/DSecdSP7DgczbfLGfb9Uqd/RttlUMEL8k+RYPrC59xNjnO0SadBK2lNp9T5PcrYQIDgK+Ax34mAGMRiZO8C+QgG974wy95CsSEnqPWuWOrrTrJ3mrLMJZJFevQi84j/ToBB2SIm/jou+v0sk/R8B3TIkdWWQ86pMTNl8c5xbmkcexdlxoLUrtO0mOS42tbiPHy71TYqYkeT/JPZ2HWEaHRJBc1IUO8THYw71qzPT7jYSnm3M4ouQ7pUTyrW17Pzz4CvecD9cUyyg6Ffb9MuHHYjtaFi2bki7gXJnkHSVZJykK4788/5bh5M5zErWTUb+dBPj6Eg7HWJLfdOR04cZ+Wx1OG11vNpDcwOyvtjPYL9WkzAqx141JPu7olCIDvihZzjeVnwJf9KDHmB2a4/hy4DsxoXY1NX42ycecl9yRr630Ba3b6KjcA5wxHxfv/0huGyVfwh7zquzNAuBOidRTY/7nmt+XkcoTSF7rzIIUNULX91cT4FP79JUkv5cJz727djJG18mIi3C2m/iWqOD3dqNcpJ8DSzJEcgkAV5FcNeXxCvhWcdEN72Tk4rtfyvSrEY/ptuf3UbtnPsn1a4k3usCLKm2CJXiqraPpT19Uu64LF/fFCs4GHdd3G8mpKbtS1Pnq4om3SghmL/k+l5Lafiea9b81yVcMJ7JTt94BqDvB/iHqsnBRgu8Ih9fsIkG/2yVclbL57ia5XkZCxTGuKY5MGcnsqZaDcp5qaitkDbqRcyQaFe29mRleLi7gFSQndSGCmyZdLqkg+XyCwb0kNypTjyQnuySAogvJHK+ZlfPUJY2+8j6SulWIVFQkhuOCHJHhugZlz8WGJYsYF24lscuGuqhGlY4Pkty4i9pV8A0meL4ik4u3ZzeaqG4jBDqzW6ZUsNEaIlXOzZC3LTHAX1+ivmI/Uy17uIra1Wv+QnLzDPhi31MEfC0BWJGJ7cZMlDfUHuuLQ5ccbwH92d5mKiGFB2RDTstJvgi+J0nuWkK3ROm0oaQotXsA36MkN/P9O4J5sjhFg12kanz2IyRf5eaolnwj7LUGkqsKVXA+yZW72GiRwljLwmgpL3JIFnPfEskXpdU0c1yKEo4vBb6/kdymi8OxBsnfVaBxNHJyJ8lXLE29lrpV81jfJQtwpzDzi5GrCWm5mQDGpz8pUfzREskX+9rZCOBOl5QnL6H+LkT2QKbv1VwcliXJBcof9scKUzVaRk/lfl0W9VmS+wj4GiX37S4USzvjNfptgw0H5EjD7JXoqyr4tuzicEwk+asK2TJqu55TxfGq2/DplJg5fL17649wZLLf4BMXed+Mved3mp2Qi3II+GaJ2utF7f6V5KYKlAT4xpL8UUWHI0rGI1PStG4jBD77vrYZ+h2Je54uC9dMqN0Ivs+VgE8jBd8okXyxr/3c/oqq4JvvHYMEjROsXFlZhMOP+b05u7duI2fv7WBv+5CA71KSK2YWVHPkTnIcXy6T9yzvgSYk34cd1VGW0UJXUWr9jNptyEv21USGdIpgblvF0q1rmmX07b3ZIhEi+G4k+coSaRIX+cySBE2lW86TTONGxtv9VMXYq7f5/kxy7ZIXJX7O/5DYbTuz1bEj1Qom1Z7u6IEvLvpRsujR3rlPS0U4O6ohQPp5xoj3UY55rqxZSEjRz1VIIk05Bn+QokFlmczvJfl8wu5LqfKLczZq3UYWfGdJnptyZ9uluDkhmFcgeXVG8nWc2v2lqPGmU41xHIf3kE6lUvUmkVLNks853T5X2TN8Nktt742GvSfB/Mvkrdc8vBkpqkHAM4nk/5ZUFlDJ92sBX8N5zn0OfN0cDl806EobY7OL5NuQ5C0liQuFFCaaXtt7Sw+wsthssBKxSrO0xSbaNyf57PvqLk2JCY9XN3evlFpQAcdnnUNQNbHgR5pdUmLbrkTywoxTU4gdeJfNS6O294YRMvNSqmRBpliqu26Wjouwf0byxXvXldDakItMeMl3DckJ3i4z0ERv95AeqZYI7G/noid+DmRbps+c0Rflv1OcYd26c3avtaqd65ex86I6X+PsII1K5LJ4I/g2MYI3pXY7DiBXC/iaAjz1Rg9OSKUqmczHdvmsDXnm3rZBiRLK8zl8O9Yqt/doxYDZNE9JEmTIqKIobbZ2sVkF3xdTHp+oyS1k51Y7wZkpQFTtesk3xn4+oAfJp5Lq4ynzICPpN5aNRAryOP5bffX5ulWTeutZXJZGqDYSasfnue0qh6G0nYd6gkiURoI3m+bKRRQlEY6rvLebcAhmJ/bTVsk+2bebZypjHiB5rFPdOs7ZtZc7PLJ4X5nUeZIWVZbGtI+TAqlSEU3H88XnvcEVyilKSOZfkxyf4eKi5JslgOrG9UWQPl8l4dNFOnaWxNLo2bdJ3lzmpNVtSRpBJccJMqG/l3hnv1zr7az9Ew5DVJWn+oVzwNUqTUMJjq9wPN84lwvoeb63WVirSiZzlIyP8YXzLbqBL37m8SS/ZOaJtjqc1otHKwV6GiR/JhM5X7iqMsl3sFM/Cr6zuoDvTZZq7u00dTgGZWP3mJQNKv1tl7EhyzzdP1qJja5hMKfu1+Wi8zjuNo99ozqU1jv4Il+3su1fjYv/HMl/y4THVFrOceExLWD9fZGUjYSk2ikhqXIk808koyVHtWwulUO7ZRvHfn8hqWEh9XK6ZykAB8QOremU4RDJ9n0dW7iO2G8fyPB0Cr65idjsoCQDNLuA7xkx/ssiHN/LEd/S3wZuh1kV8H2tjOMrU7816Jbe5ot2zLYmhdqikuZ4bzUBvhMTlZtiZssPhWjNge/ZkhrHhfR1Wo6Lk/5WMzKaXLK6OzPFIT+i1FEvtnKNoJHzdHeX2GxcmC+XSL5432mJPbeDAr5U8me8d8eMw5Hi4k7ISSjpbwWSF2SqhxaJmsktkm/qxvHVbRSdDfv5/QKiQVe3rpmzfaS+3GCiPNgPxKZsJKiWHaQgdjuzIWfQFdzJlZ2IfZ/UJeFTnZGHLDxYOwovseQ7NAG+b6vDkAHfWSU23/mSPpVSu9vZntyU5PMk86e7gC/SL5/JxF5T+4F/xRfOP2vUNtyLb/OlHIeFIrn6MpuAIvi+W2LznSf3psC3rVAjQwm7TKXo+0rAp+OZKR50LlMm9qmV4ms77iV0OE5KSL6LJXrgJV+UFOckJF/LUS0NF17T2O78zI6wwm2DnFHmlUqfW7ki236Xmcaed6lJ4ReZVnHqKkqMbyfAdwnJsQnwNYRCOSdh8y10qUq5tPdXc9Fx8bk9HG0Jgb1JzYQS82Gy7K/NbccsrDjQqnXO3ehLtwEvsVRd2fcLEvswflECvijJzk1IvoWpvLaElJpq+ydyeziGJAS2oQNZrl5Lk+SpbpOQgi72eW6OuqnbyJHHX4meopd+moYuobVBF09doQtozy1xOE5OSSsnpW4uSaMfkt1lk3N7LBIvxAHCH3p1Hj/bXrXKHR3gRXpjY5vweamawwKgsa7Selygy1OFsl0xw+9KYqV3Eo4RO62ReDEmWbaK8oSppIIb+MIhKI0K9uuWUsJ2yOUZFpZ5vSLrQ1VGVerFY6DukPpzAwmnYbxV//Rq95cGzFDicJydMO4HXTJpf2Z8Y2VPRIv5U3wu1ASICubFeCG/te8oST9fZj/WbenI4ygBjhSb6S0JyRcBtKILS7XU5kuAT1XcmYnEgiXCcxmV3bB6yznnIPZzSrcoRCLoP1P2h3REss6XdPxa6o2Cg9F0NMgCOdOhL1EEZwLJ3yTAd2mJ5Iv3fj0h+UqLYTvwHp+JSKTS3Pt6+Oyv4KLjqtouqjGrlnqjC764H+MqWcgl6tu58l/XJtTuJZJO5SVflK4nJjYPtcqIYUfxfNqVoEg5HHtUBYyTstOMKH/KvQw18EbZ2VhV8vNI8hCRfI0E+K5LOBzzJNE0J/m+4MDXFtWbBY1L3R9MFAuKTsITUnaj0eWlCwn1uy4XnUo0vo5ivHjOxjpGUcT2WZV8DkAKPiWZL8xkpajk+7xTm0NCDO+Ysvkc17ejbEXUcFhL0vkn9kIGp863qNuLA74IileRfEDA9zlPewj4VnIOx6CrrNlMSL4+pzbbrnrTkyS3yBHDAr5NpGpBKi3rwoStWjXpsy7S8yKDLy7q62wzd+E8z5TNt5Lj2/5Z4NHfk3jOgS4RINppD0jZsbISFKsKx5giqufkpGfdll3Jt7XVGi6c2u0Tu7ApvNjlCcl3fAKwfvfaLAGrOht3CLFdtu+3IZxc26nvNsmd6kjE8ge+14stpQ5Hf4bs/VkCfJ9XYto9JxK6u7gdaINS3mIgF0VwdMvBbr9tjETcz0WnPdY23HJCs6jke0TAd3DCdmqIZDs3wfN9wqnYkHAY3iDnb6in/H3/vBJObgfLMolhOm9z1tTIcib5NpUFJcn3JySfJnieIYu/BE9XYvO9xkqCeY7whBTHl1G9U/jCgX2akrVHrXKXT4djIyldNkjyrRnwRelzslwbVd9bMiSx5uRN5guH7Q0mdoV1Lb5jP8+RkrNDxlEO1Nzc8in51pU9rE9IKYe+DPjmivRq28aerUukV59whBcnpOZuJQRzqtL71iT/RyT13rXKXcZtvBJQrC7htftJrpXyPOX6g1wGyEN84fTtZslzgtvBNpSqf5JQ24t5zfa3vU397l2r2+UTkHGxx9gGHvU8m4mNQBrm0qqiN5dFFpzUmuOC97dZpkxXkrdOYf8XA5+A6yh3ek8jAb5+oUyUmpkn/TW6eKv7yOZvLW3RVwF8QYqL17bdvwDdEiXSu2wb4SwFZibMtbk4KIsVdqzg3GwtezFI8oDaXnt5Ak9V6YZWyDCUZAAr3aEG/3u72V0CvlUsdYlGOK9dVwF4mdt9w7ARz5AjS19VAXzqvBxoHvJPamfh5Q2+XtOPopr+qHmst0QHpQcVvzbJGbXdVrde1XSUfptZXl+lnfwJqqQGXt2qAc/bbvbzCsMAcK1i6zb6aroMxHWrW93qVre61a1udavby4I6WF4N5ZdqTMuq07A0uXwu6zpZ+nZpcwV1F1bo4Z4CAEMIxTIyyakYaDGa47NJ75UioY2LsY/489KOJYTAzDx0hvMM+3xB55BkY8TmdGlQuywc0LY80hSjkSxQNg+9zpHbX/xW25wUk2JHpCRaFJefBDAZQEekGlUq2vfnATwO4F4At4QQHokADCF0XkLQHQRgHRt/AaAfwDUhhJ+N9NjiW09yKwD72DODzBPdHBLAUwAeA3AbgNvs/oBFImUkJd4nAEyRdewD8KMQwk1VpJXMZ7A5PAfAu+SSo0MIRxgwuVRjNwQ/yN7bE1aSK9b+6GkX/EgCzw6c8+0M+1//aEgr2eDdSyss1vuhkZTYMg/3Jp754V6krHy+j7i9JLHuyzZing27RZH6JIA2gEEAQ+6rnfi9DWASgNkAbiC5fwihHW2ekXiLe2xx/AtNKrcBPOsk0Ei3QXlmOzFvrcScAcCWAL5J8iI75C4spbmj9z4h6xjH9fwwu97W7o/Sr22SdBunLZcKeE0Ty/rVdA6FiuGGqbQWgPEAziT5nhBC+yWKSabGP9q2Z8jMWVPG0xSVG+clgnUvAGeY+hupw1JGch4etPvjy1NY//eNxAvd6PK/fvch+u3hhU3ogE0kAZxKcg0Axcs82bHhvuK8UeyuMfbSvofkm0IIHbNFuQyMP9qfp5stv4Kt81gAvwBwudmLnaUZb5KGMHDdA+BLAk4CWBnA+wBMs+viW9YGsAqA/UIIJ5idUMhb3EjQNZXpjrI+en3zSvpajOoYzoLZXBwK4Nfygq4FYAaA/WWsFEn4DgBX+/HIOBvuMw53nCFh5xWOLomarRFCeNhquXwSwEYArgNwSgihFT1bpYV6nlPr5PeukAxJXp9ZuH6pO9KS8qoFycuFZgkV8tWaua1/QlL2VejjhkQhnZO9UV2hr0aFMUfj+wPuWKm4s2zPzH1HuOvi9x+rsV61booeKSXOxe9cPRbaOJtd5q8ne03zFHsZazeJ98//2SQrtdIXQlhodeh2tbeaYsusZweatAzlHZITAbwBwLrm6j9t9sPNIYR7ZdKLBACD2Y1jrI+NAEw1Z+LPAK4LITxBsgpN0LC++s1w3gjA2iat7wfw+xDCbSNAD40zU6PP+o7S/xwAR9rvzIEgPpfkJABbGE001e6bb3N3YwjhKeHcyqQfTZWvaZ97AwArmhq9KYRwp4BpIoANHUWkZlMHwB/MTGjIWFczp2mqfTUB/MXm9cYQwjNLENAlEu9GDwTdOCPHKXXE1Z5PchW7dpyVcn0oQy08Y0Vz1k9IJt12eECGLiHJh0l+iuRvZfxe4g1IuGc/V8KW7gSdq0nukHtLK0q8ve3esfG7Xb+1O5ssVog62Um8LUiebp8t1x4ieYxUe284iafruK9tVH800c9Ckt8iuZLd/7bEmbl0p0u+UuZiWzsf5G8lY32A5GFLnLBUBXiu5ELTasw9LPe0BXhjbHfWjW7AC+WrJf97jOR06T9+6UZsLQk25FSqP25zKAU8OQZAAfq8jKcjk/7xHFdVAXi7JO4Zb/RJStXuaddMIHmc+1xtqUY15Daax83mk2WdfueOoeqQvNudkdGSIkNt2ejeR3I3V3ZXjzCN90+1ApenOYC2Xf/+AOirbeddIBm62k9R1ZKMuq9jdUFipKMhjsbD9vtlADY1kRwXb4wT2YWpotUAXGzE5L12fQfAdwC8O4p1+1KPOsj/ms7IV13dsgPxZst4aJ5mv3NS4v+/RvL+EMK8HtUuARxs8xPHOh7ATqbiOvb3IXv2bQB+ZffOAPBZ4fyCOCHBqdPC+tgKwIVWi3koEz3ZSJgHpV3itQsBbG/PvlL4OiZMsYZFYfYF8FF7JrqMtWN9bg/ge/Y5kxIvvgXXZQzRXUj+Va5d7Fh0kkcnDighyftI/lTO/UrWAbbnfDBxvFOnREWmDjE51fqa7WoPa/3in1tpWn80Z2HjnZA4kiAn8YqSMXopVJh22ErU+ngxGRZ2iX7Qzd17rJ87EnPS6dJPnNu/kPxQl2tbJNcyiXeXO/kod59fl91zzkVE7GtIXupc5LUAvE7euiBvQgHgTwC+Yj/3CcVwLoCPhRCetEX8DIBj7W2I182wEw7vA/AFeeOCXHcTgK+b4bqqSbE9RPLq2x7fxiPtbw1xhO4AMDOE8GdbsN0BXGBcVXzeugDeGUI4W52fCqTyUII2aTpa5CkA7wsh3GLOThFCeM7CWzebdngAwI9NCj1uXNpMi0sH+SosnnpegnahjOlsAHcDWN+onQFH60wxp+Mgu39Tk2qFk6RjQgjz7WyNK6yfPwG4yGikpwGMM6n4QfcMGnF+aUridXtz/emE8e08ywx9X9n8gYwavyJBgXzIDg/xx2XSKJwxiX7muutjX3NJvjZRrb1FcrNEP8c6O6ggeX6OkslIvKJk3obcoXrzSR4omiT2exjJr5pXm5q3892heiR5S8K56IjNvpfrY1+RdvoZPiXX7OTmNa7rOmLzH2c00fjMWC9L0DuXd6NTCtH1IeNe097OW41oPFveuij1/khymkQ5Is0wP/HMTS0GTMmwaABYAODjIYRBA1909zuWLTEDwOZyT5R4O7o3vwngIQArknyjSOQCwCMumhMAbGY2Xrti7lzMRGk5W2eCRQAosc8pAE4n2QkhnBnBF0L4csbOjmTvlQBmiRQHgLEGBm8H9gG4PIRwsUnWKM1/DOCvZqerJN9IXrKJWbG+KBNmIIQwJzFWiE18ndFuOtaBMuDlQBacAb8AwPcBzLGfN3aqBQB2AbBbyUI1BTCThQFvyDNvDyHcZzzQoJM+BYBfGvC8Olw7YQ5MBXBtZix0ztIEe7EWVFCz0Rz4GIB54sTAIj7/DuDz8oz48pxE8hIAj0gkYGcAewLYxEyKJoDnSN4JYCVxEFAhbnqTcH1tA00Li9K0Jic4v7aNodMlDatlYH+bgWtji14Fks8a37eOjJXdCOS42JrhEewNoAPnswA+aZJovOl2n1QAkwBwtoJe0xGw9Scm83EJ56TI4UedfQqJk3p7h2L/ITOeomI827+sALAgEqbSngZwuHGcHxXJP2RAek8I4SSzcb9W8qK+0Y2r6CJ9YURvoanrxkwMKxkGQNPAuzmAUwFMz1w7Xe5pOG2UnNRoTN4O4DUANgPwWosnKkjaANYEcITc13ILHR86YF+RwhhwCQhjROW1EuAdZ9IgN1srJMBaYPHEVs0S6XdffjwDdt24BEi7LXRTzqONhHustXJ+4noCmGagvMJAp6lVvrWWKqXmBXNhOMhrAlhAch2jgaZj8dQ5Px9DyGypKLPxhmKGsb0pX7KHBRlEAeAgkqeZzfCw8UaFeKU/M9tvnBtIw36P4O83sL/fSS2Yhz0ewELxMDUMtm1C4kXvkfLCNAHcBeAwA2s7IUEK4bmivdZLjmHDmQvBpEQrcX6GvhCfMdNgoXCewbzbu+znTU09EtX3yIx0KtgggOOMf33emIAoYO61UGbTwn2r5cZaBryGyzr4NYDfGMo7Ij4nATgshHAwybsB7OCMybVCCBf0EIC+ywGobZP9yRDCMe6NalkGxS4JMrsB4Hr3oQvr69oQwt9GYVEA4BkzrlW1xBjxIY7cjZ9zgtFCkdiOqviHAD4SQnjS5mZNAGfatS/FRquFANaz+Y6OZXyhvwXgkBDCP2ys65j9Pz011kYFsVzghd1GRyUmuwNgfytsfba86RGYW5L8oQ1EY75vJHknyW9KbLcJ4HJ7k5rOPphrFMnaRmCuYXTEBWJoK2DHG/CedRzfRABXktzGxaE3sKOmbjDiuDmMtHkC2NYKP+5qZPsuthfiN6ZGiSWTbG8XDlGjAJdG0Nl6PCKRjpcCeB2bvwnuhQ4A5kXQ2VgfBHBNbqxVdzu1zaO8guS1ALYTCdO2STs2hLAfySgVW/b2FgD2BrALyZsMCGtgUQp1A8DGJJ8OIRxKsj+EcL/xZx+UPuKHPNxomyfMKJ8kH8y/ROPM6TkDwKdNRfTbuDcxz/ZGko/ZRE6z7zC64W0mUatu6Yue41FdKKqGs6WfM8kwS+1E+//R9jJGyb29mQl0nmLjRVK9DRvvAnux9XOfYubQrfa3Xc3DV8qqUj7eYtkpkj2xqyMfNdT2ajvcZKHL1xvKENFtufZEGc+aFpbTM15T/Qy5/yuBfIr1N5Hk7RKKamfGo8kMtFDaComzbLsRyErcakJD232OOH+HWn8/SIQJmSCLtcVr7rRx3pLI0jk2lW1D8lYXJqTZ6vH/MxIE8pCdQnlR4hRKT5SnQoYkebWq2o4Ep/ULxssESc/+hfBgcUNJ9LSOCyH8CYu2/T0nEiZ6qy27p2X3FWJIPxbfdlMp7zTJ1u/G0zGnZFBsokH76oiXFW2sf5j0utOeFYRgjmMatO+U8TzURZ0V4s3pnHXEuaIj1GPwP4YCj7SM7YZJ8yft+UOSCDAoJk1b6BndSFSIfevXsKgw/qHEtUz8PzIa/2nrOIAlNzgFeTZt/nU8fSrxUtsb71osfwqLFZbesyQ0NMOu2VKO5yxrd5N8u8sri1JlEwmt5dolshUvtb0x5oGtSvLMLkFtWt7aHMcTptKihrO9kVYP+cckt9NUMPt5Gwn059ohEhrTPseRvCdxfZT8/jjU+xPXni2fc2bm+bEG9JvdCekpafyJBLYeiGlRBDAXwOqOBnnI8z0hhMjVXGLB5FUMxdEB6LcUqkYI4XcAdia5PYDdza6aam/EoxZYvgrAZSGE5136UZSufwTwFjtXbA9LUHiFvUV/BHCJpS5NNoZf03luiLyXjedxAAeQPMlScza3RIAxJkHusXt+GkJ4NNp2CRolSoXrTUq1S5w0JaYft+zhW0MIf01kHDdDCDdaeHEmgDdbNvCKJvnvwKLN2deRfNI41OhRLrBxHSN/jzZ8zDIqjPiNL9Jcs7V1zW+Ssd8hny+I1P27zc2Vll0zy2zPDYyi+pvde54lQbQtchPH+hiAMKwtdRUPCqlc6iB3oEiV3Wo9PKPR66bm0Wq5vSa5w1tS8dDhrle3/RVV919U3GvRzD3j/wHaZcaDY3C5OAAAAABJRU5ErkJggg=="

st.markdown(f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
[data-testid="stElementContainer"]:has(style), [data-testid="stElementContainer"]:has(iframe[height="1"]),
[data-testid="stElementContainer"]:has(iframe[data-testid="stIFrame"]) {{display:none;}}
@keyframes subir {{ from {{opacity:0; transform:translateY(10px);}} to {{opacity:1; transform:none;}} }}
@keyframes brilho {{ 0% {{background-position:-200% 0;}} 100% {{background-position:200% 0;}} }}
@keyframes pulso {{ 0%,100% {{opacity:.55;}} 50% {{opacity:1;}} }}
.stApp {{background:
    radial-gradient(1200px 500px at 85% -10%, rgba(42,120,214,.10), transparent 60%),
    radial-gradient(900px 400px at -10% 10%, rgba(0,21,100,.07), transparent 60%), {FUNDO};}}
/* cabeçalho Rede Bahia */
.bi-top {{position:relative; overflow:hidden; border-bottom:0; padding:14px 1.6rem 14px;
    background:linear-gradient(110deg, #001564 0%, #062a8c 55%, #0b3fae 100%);
    box-shadow:0 8px 24px rgba(0,21,100,.18);}}
.bi-top::before {{content:""; position:absolute; inset:0; pointer-events:none;
    background:linear-gradient(105deg, transparent 35%, rgba(255,255,255,.10) 50%, transparent 65%);
    background-size:200% 100%; animation:brilho 7s ease-in-out infinite;}}
.bi-top::after {{content:""; position:absolute; left:0; right:0; bottom:0; height:3px;
    background:linear-gradient(90deg, #00c2ff, #2a78d6, #7b5cff, #00c2ff); background-size:200% 100%;
    animation:brilho 6s linear infinite;}}
.bi-top .marca {{display:flex; align-items:center; gap:14px; position:relative; z-index:1;}}
.bi-top .logo {{height:44px; width:auto; display:block; filter:drop-shadow(0 2px 6px rgba(0,0,0,.25));}}
.bi-top .sep {{width:1px; height:36px; background:rgba(255,255,255,.25);}}
.bi-top h1 {{font-weight:700; letter-spacing:.1px;}}
.bi-top .sub, .bi-top .meta {{color:#b9c6ea; position:relative; z-index:1;}}
/* abas com efeito vidro */
.stTabs [role="tablist"], .stTabs [data-baseweb="tab-list"] {{background:rgba(255,255,255,.72) !important;
    backdrop-filter:blur(10px); -webkit-backdrop-filter:blur(10px); border-bottom:1px solid {BORDA} !important;}}
.stTabs [role="tab"] {{border-radius:8px 8px 0 0;}}
.stTabs [role="tab"]:hover {{background:rgba(42,120,214,.06);}}
.stTabs [role="tab"][aria-selected="true"] {{box-shadow:inset 0 -3px 0 #2a78d6;}}
/* cartões */
[class*="st-key-card"] {{border-radius:14px !important; border:1px solid rgba(16,24,64,.07) !important; position:relative;
    box-shadow:0 1px 2px rgba(16,24,64,.04), 0 8px 24px rgba(16,24,64,.05);
    transition:box-shadow .25s ease, transform .25s ease, border-color .25s ease;
    animation:subir .55s cubic-bezier(.2,.7,.2,1) both;}}
[class*="st-key-card"]:hover {{transform:translateY(-2px); border-color:rgba(42,120,214,.25) !important;
    box-shadow:0 2px 4px rgba(16,24,64,.05), 0 14px 32px rgba(16,24,64,.09);}}
.vt {{font-size:.9rem; font-weight:600; letter-spacing:.1px;}}
/* KPIs */
.kpi {{border-radius:12px; border:1px solid rgba(16,24,64,.07); border-top:0; position:relative; overflow:hidden;
    box-shadow:0 1px 2px rgba(16,24,64,.04), 0 6px 18px rgba(16,24,64,.05);
    transition:transform .25s ease, box-shadow .25s ease; animation:subir .5s cubic-bezier(.2,.7,.2,1) both;}}
.kpi::before {{content:""; position:absolute; left:0; right:0; top:0; height:3px;
    background:linear-gradient(90deg, var(--c), color-mix(in srgb, var(--c) 35%, #ffffff));}}
.kpi:hover {{transform:translateY(-3px); box-shadow:0 4px 10px rgba(16,24,64,.06), 0 16px 32px rgba(16,24,64,.10);}}
.kpi .v {{font-weight:700; letter-spacing:-.4px;}}
.kpis .kpi:nth-child(1) {{animation-delay:.02s;}} .kpis .kpi:nth-child(2) {{animation-delay:.06s;}}
.kpis .kpi:nth-child(3) {{animation-delay:.10s;}} .kpis .kpi:nth-child(4) {{animation-delay:.14s;}}
.kpis .kpi:nth-child(5) {{animation-delay:.18s;}} .kpis .kpi:nth-child(6) {{animation-delay:.22s;}}
.kpis .kpi:nth-child(7) {{animation-delay:.26s;}} .kpis .kpi:nth-child(8) {{animation-delay:.30s;}}
/* campos e botões */
[data-baseweb="select"] > div, [data-testid="stMultiSelect"] [data-baseweb="select"] > div {{border-radius:10px !important;
    transition:box-shadow .2s, border-color .2s;}}
[data-baseweb="select"] > div:hover {{box-shadow:0 0 0 3px rgba(42,120,214,.10);}}
.stButton button, .stDownloadButton button {{border-radius:10px; transition:transform .15s, box-shadow .2s, background .2s;}}
.stButton button:hover, .stDownloadButton button:hover {{transform:translateY(-1px); box-shadow:0 6px 14px rgba(42,120,214,.18);}}
[data-testid="stSegmentedControl"] button {{transition:all .2s;}}
/* botão de expandir no canto dos cartões (os dois com janela própria e todos os outros gráficos) */
.st-key-exp_calor, .st-key-exp_curva, [class*="st-key-zoom_"] {{position:absolute !important; top:8px; right:10px; width:auto !important; z-index:3;}}
.st-key-exp_calor button, .st-key-exp_curva button, [class*="st-key-zoom_"] button {{min-height:0; height:30px; width:30px; padding:0;
    border-radius:9px; border:1px solid rgba(16,24,64,.10); background:rgba(255,255,255,.9); color:#2a78d6; opacity:.75;}}
.st-key-exp_calor button:hover, .st-key-exp_curva button:hover, [class*="st-key-zoom_"] button:hover {{background:#2a78d6; color:#fff;
    transform:scale(1.06); opacity:1;}}
/* janela expandida */
[data-testid="stDialog"] [role="dialog"] {{border-radius:18px; box-shadow:0 30px 80px rgba(0,21,100,.25);}}
.mini {{display:grid; grid-template-columns:repeat(auto-fit, minmax(150px,1fr)); gap:8px; margin:4px 0 10px;}}
.mini div {{background:linear-gradient(180deg,#f7f9ff,#eef3fd); border:1px solid rgba(42,120,214,.12); border-radius:10px;
    padding:8px 11px; font-size:.72rem; color:{TINTA2}; animation:subir .45s both;}}
.mini b {{display:block; font-size:1.05rem; color:{TINTA}; margin-top:2px; font-variant-numeric:tabular-nums;}}
.vivo {{display:inline-block; width:7px; height:7px; border-radius:50%; background:#00c2ff; margin-right:6px;
    box-shadow:0 0 0 0 rgba(0,194,255,.6); animation:pulso 4s ease-in-out infinite; vertical-align:middle;}}
/* ---------- animações dos gráficos ---------- */
@keyframes barY {{ from {{transform:scaleY(0);}} to {{transform:scaleY(1);}} }}
@keyframes barX {{ from {{transform:scaleX(0);}} to {{transform:scaleX(1);}} }}
@keyframes desenha {{ from {{stroke-dashoffset:4000;}} to {{stroke-dashoffset:0;}} }}
@keyframes surge {{ from {{opacity:0;}} to {{opacity:1;}} }}
@keyframes surgeZoom {{ from {{opacity:0; transform:scale(.97);}} to {{opacity:1; transform:none;}} }}
@keyframes larg {{ from {{width:0;}} }}
.js-plotly-plot .barlayer .point path {{transform-box:fill-box; transform-origin:50% 100%;
    animation:barY .75s cubic-bezier(.2,.85,.25,1) backwards; animation-delay:var(--d, 0ms);}}
.st-key-v_pct_meta .js-plotly-plot .barlayer .point path {{
    transform-origin:0% 50%; animation-name:barX;}}
.js-plotly-plot .barlayer .point text, .js-plotly-plot .barlayer .bartext {{animation:surge .45s ease backwards;
    animation-delay:calc(var(--d, 0ms) + 420ms);}}
.js-plotly-plot .scatterlayer .js-line {{stroke-dasharray:4000; animation:desenha 1.4s cubic-bezier(.45,.05,.25,1) backwards;}}
.js-plotly-plot .scatterlayer .js-fill {{animation:surge .9s ease backwards;}}
.js-plotly-plot .scatterlayer .points path, .js-plotly-plot .scatterlayer .textpoint {{animation:surge .5s ease backwards; animation-delay:.75s;}}
.js-plotly-plot .heatmaplayer image {{animation:surgeZoom .8s cubic-bezier(.2,.8,.2,1) backwards; transform-box:fill-box; transform-origin:center;}}
.js-plotly-plot .heatmaplayer text {{animation:surge .5s ease backwards; animation-delay:.5s;}}
/* o gráfico cresce suavemente quando muda de altura (ex.: mais bancos no período) */
.js-plotly-plot .svg-container {{transition:height .6s cubic-bezier(.2,.8,.2,1); overflow:hidden;}}
/* tabelas: linhas entram em sequência e as barrinhas crescem */
.rk tr {{animation:subir .45s cubic-bezier(.2,.8,.2,1) backwards;}}
.rk tr:nth-child(2) {{animation-delay:.03s;}} .rk tr:nth-child(3) {{animation-delay:.06s;}} .rk tr:nth-child(4) {{animation-delay:.09s;}}
.rk tr:nth-child(5) {{animation-delay:.12s;}} .rk tr:nth-child(6) {{animation-delay:.15s;}} .rk tr:nth-child(7) {{animation-delay:.18s;}}
.rk tr:nth-child(8) {{animation-delay:.21s;}} .rk tr:nth-child(9) {{animation-delay:.24s;}} .rk tr:nth-child(10) {{animation-delay:.27s;}}
.rk tr:nth-child(n+11) {{animation-delay:.3s;}}
.rk .bar {{animation:larg .9s cubic-bezier(.2,.8,.2,1) backwards; animation-delay:.25s;}}
.kpi .v {{transition:color .3s;}}
.kpi .v.contando {{color:#2a78d6;}}
@media (prefers-reduced-motion: reduce) {{ *, *::before, *::after {{animation:none !important; transition:none !important;}} }}
/* painel da meta: quadros entram em sequência */
@keyframes pop {{ from {{opacity:0; transform:scale(.92);}} to {{opacity:1; transform:none;}} }}
.pg {{border-radius:12px; background:linear-gradient(180deg,#f7f9ff,#eef3fd); border:1px solid rgba(42,120,214,.10);
    animation:subir .5s cubic-bezier(.2,.7,.2,1) backwards; transition:transform .25s, box-shadow .25s;}}
.pg:hover {{transform:translateY(-2px); box-shadow:0 10px 24px rgba(16,24,64,.10);}}
.pg .c {{border-radius:9px; animation:pop .5s cubic-bezier(.2,.8,.2,1) backwards; box-shadow:inset 0 -2px 0 rgba(0,0,0,.08);}}
.painel .pg:nth-child(1) {{animation-delay:.02s;}} .painel .pg:nth-child(2) {{animation-delay:.07s;}} .painel .pg:nth-child(3) {{animation-delay:.12s;}}
.painel .pg:nth-child(4) {{animation-delay:.17s;}} .painel .pg:nth-child(5) {{animation-delay:.22s;}} .painel .pg:nth-child(6) {{animation-delay:.27s;}}
.painel .pg:nth-child(7) {{animation-delay:.32s;}} .painel .pg:nth-child(8) {{animation-delay:.37s;}} .painel .pg:nth-child(9) {{animation-delay:.42s;}}
.painel .pg:nth-child(10) {{animation-delay:.47s;}}
.painel .pg .c:nth-child(2) {{animation-delay:.12s;}}
.leitura {{border-radius:10px; border-left:3px solid #2a78d6; background:linear-gradient(90deg,#f1f5ff,#f7f9ff);
    animation:subir .5s cubic-bezier(.2,.7,.2,1) backwards;}}
/* abas fixas com sublinhado azul ([role=tab] = versões novas do Streamlit) */
.stTabs [role="tablist"] {{gap:0 !important; margin:0 -1.6rem 14px; padding:0 1.6rem;}}
.stTabs [role="tab"] {{padding:0 16px !important; white-space:nowrap; height:42px;}}
.stTabs .react-aria-SelectionIndicator {{display:none;}}
/* o cabeçalho do próprio Streamlit (invisível, mas no Streamlit Cloud fica por cima do canto superior direito)
   não pode capturar os cliques: o nosso cabeçalho fica acima dele */
header[data-testid="stHeader"] {{pointer-events:none !important; height:0 !important; min-height:0 !important; background:transparent !important;}}
header[data-testid="stHeader"] * {{pointer-events:none !important;}}
[data-testid="stMain"], [data-testid="stAppViewContainer"] {{overflow-x:hidden;}}
/* cabeçalho (faixa azul com logo, datas e botão do modo escuro) */
.st-key-topo {{z-index:1000100 !important; position:relative; overflow:hidden; width:100vw !important; max-width:none !important;
    margin:0 0 0 calc(50% - 50vw) !important; box-sizing:border-box; gap:0;
    padding:12px max(1.6rem, calc(50vw - 750px + 1.6rem)) 13px !important;
    background:linear-gradient(110deg, #001564 0%, #062a8c 55%, #0b3fae 100%); box-shadow:0 8px 24px rgba(0,21,100,.18);}}
.st-key-topo::before {{content:""; position:absolute; inset:0; pointer-events:none;
    background:linear-gradient(105deg, transparent 35%, rgba(255,255,255,.10) 50%, transparent 65%);
    background-size:200% 100%; animation:brilho 32s ease-in-out infinite;}}
.st-key-topo::after {{content:""; position:absolute; left:0; right:0; bottom:0; height:3px;
    background:linear-gradient(90deg, #00c2ff, #2a78d6, #7b5cff, #00c2ff); background-size:200% 100%; animation:brilho 36s linear infinite;}}
.st-key-topo [data-testid="stHorizontalBlock"] {{position:relative; z-index:1;}}
.st-key-topo .marca {{display:flex; align-items:center; gap:14px;}}
.st-key-topo .logo {{height:44px; width:auto; display:block; filter:drop-shadow(0 2px 6px rgba(0,0,0,.25));}}
.st-key-topo .sep {{width:1px; height:36px; background:rgba(255,255,255,.25);}}
.st-key-topo h1 .tela {{display:inline-flex; position:relative; width:30px; height:19px; margin-left:8px; vertical-align:-3px;
    border:2px solid rgba(255,255,255,.75); border-radius:4px; overflow:hidden; background:#0b1430;
    box-shadow:0 0 10px rgba(0,194,255,.35), inset 0 0 6px rgba(0,0,0,.6);}}
.st-key-topo h1 .tela::after {{content:""; position:absolute; left:50%; bottom:-6px; width:12px; height:3px; transform:translateX(-50%);
    background:rgba(255,255,255,.6); border-radius:2px;}}
.st-key-topo h1 .tela i {{flex:1; height:100%; animation:cor 9s ease-in-out infinite;}}
.st-key-topo h1 .tela i:nth-child(1) {{background:#e8e8e8;}}
.st-key-topo h1 .tela i:nth-child(2) {{background:#f2d43a; animation-delay:-1.3s;}}
.st-key-topo h1 .tela i:nth-child(3) {{background:#35c9d8; animation-delay:-2.6s;}}
.st-key-topo h1 .tela i:nth-child(4) {{background:#3fbf4f; animation-delay:-3.9s;}}
.st-key-topo h1 .tela i:nth-child(5) {{background:#c44bc0; animation-delay:-5.2s;}}
.st-key-topo h1 .tela i:nth-child(6) {{background:#d9433b; animation-delay:-6.5s;}}
.st-key-topo h1 .tela i:nth-child(7) {{background:#2a4fd6; animation-delay:-7.8s;}}
.st-key-topo h1 .tela b {{position:absolute; left:0; right:0; top:-30%; height:30%; pointer-events:none;
    background:linear-gradient(180deg, transparent, rgba(255,255,255,.55), transparent); animation:varredura 5.5s linear infinite;}}
@keyframes cor {{ 0%,100% {{filter:brightness(.75) saturate(.8);}} 50% {{filter:brightness(1.12) saturate(1.1);}} }}
@keyframes varredura {{ from {{top:-30%;}} to {{top:110%;}} }}
.st-key-topo canvas.sinal {{position:absolute; inset:0; width:100%; height:100%; pointer-events:none; z-index:0;}}
.st-key-topo h1 {{font-size:1.15rem; font-weight:700; margin:0; padding:0; color:#fff !important; letter-spacing:.1px;}}
.st-key-topo .sub {{font-size:.78rem; color:#b9c6ea !important; margin-top:2px;}}
.st-key-topo .meta {{font-size:.74rem; color:#b9c6ea !important; text-align:right; line-height:1.5;}}
.st-key-topo .meta b {{color:#fff !important; font-weight:600;}}
.st-key-topo [data-testid="stMarkdownContainer"] p {{margin:0;}}
.demo {{margin:10px 0 2px; padding:8px 14px; border-radius:10px; font-size:.8rem; color:#6b4e00; border:1px solid #f0c24b;
    background:repeating-linear-gradient(135deg, #fff6d6 0 14px, #fff0bf 14px 28px);}}
.demo b {{color:#4a3600;}}
.st-key-tema_btn, .st-key-pdf_btn {{display:flex; justify-content:flex-end;}}
.st-key-pdf_btn button {{background:rgba(255,255,255,.08) !important; color:#dbe4ff !important; border:1px solid rgba(255,255,255,.3) !important;
    border-radius:999px !important; padding:5px 15px !important; min-height:0 !important; white-space:nowrap; box-shadow:none !important;}}
.st-key-pdf_btn button:hover {{background:rgba(255,255,255,.18) !important; border-color:rgba(255,255,255,.55) !important;}}
.st-key-pdf_btn button p {{color:#dbe4ff !important; font-size:.78rem;}}
.st-key-tema_btn button {{background:rgba(255,255,255,.08) !important; color:#dbe4ff !important; border:1px solid rgba(255,255,255,.3) !important;
    border-radius:999px !important; padding:5px 15px !important; min-height:0 !important; font-size:.78rem; white-space:nowrap;
    box-shadow:none !important;}}
.st-key-tema_btn button:hover {{background:rgba(255,255,255,.18) !important; border-color:rgba(255,255,255,.55) !important;}}
.st-key-tema_btn button p {{color:#dbe4ff !important; font-size:.78rem;}}
@media (max-width:700px) {{ .st-key-topo .meta {{text-align:left;}} }}
""" + (f"""
/* ---------- modo escuro ---------- */
.stApp {{background:radial-gradient(1200px 520px at 85% -10%, rgba(42,120,214,.16), transparent 60%),
    radial-gradient(900px 420px at -10% 10%, rgba(0,60,200,.12), transparent 60%), {FUNDO} !important;}}
.stTabs [role="tablist"], .stTabs [data-baseweb="tab-list"] {{background:rgba(19,28,49,.78) !important;}}
.stTabs [role="tab"]:hover {{background:rgba(90,152,230,.10);}}
.stTabs [role="tab"][aria-selected="true"] {{box-shadow:inset 0 -3px 0 #5a98e6 !important;}}
[class*="st-key-card"] {{border-color:rgba(255,255,255,.06) !important; box-shadow:0 1px 2px rgba(0,0,0,.4), 0 10px 28px rgba(0,0,0,.28);}}
[class*="st-key-card"]:hover {{border-color:rgba(90,152,230,.35) !important; box-shadow:0 2px 6px rgba(0,0,0,.45), 0 16px 36px rgba(0,0,0,.4);}}
.kpi {{border-color:rgba(255,255,255,.06); box-shadow:0 1px 2px rgba(0,0,0,.4), 0 8px 22px rgba(0,0,0,.3);}}
.kpi::before {{background:linear-gradient(90deg, var(--c), color-mix(in srgb, var(--c) 30%, {CARTAO}));}}
.kpi .v.contando {{color:#6aa6f0;}}
.mini div {{background:linear-gradient(180deg,#17223b,#131c31); border-color:rgba(90,152,230,.18);}}
.st-key-exp_calor button, .st-key-exp_curva button {{background:rgba(19,28,49,.9); border-color:rgba(255,255,255,.14); color:#8fb8f0;}}
.st-key-exp_calor button:hover, .st-key-exp_curva button:hover {{background:#2a78d6; color:#fff;}}
[data-testid="stDialog"] [role="dialog"] {{box-shadow:0 30px 80px rgba(0,0,0,.6);}}
.stButton button:hover, .stDownloadButton button:hover {{box-shadow:0 6px 16px rgba(42,120,214,.30);}}
.xf {{border-color:#3d6fb8;}}
/* gráficos mais vivos no fundo escuro: leve brilho nas linhas e cores um pouco mais saturadas */
.js-plotly-plot .scatterlayer .js-line {{filter:drop-shadow(0 0 3px rgba(255,255,255,.22));}}
.js-plotly-plot .barlayer .point path {{filter:saturate(1.1) brightness(1.06);}}
.js-plotly-plot .scatterlayer .points path {{filter:drop-shadow(0 0 2px rgba(255,255,255,.3));}}
/* componentes do próprio Streamlit (o tema dele fica claro; aqui eles ganham as cores escuras) */
.stApp, .stApp p, .stApp li, .stApp label, .stMarkdown, [data-testid="stMarkdownContainer"],
[data-testid="stCaptionContainer"], [data-testid="stExpander"] summary, .stApp h1, .stApp h2, .stApp h3, .stApp h4 {{color:{TINTA};}}
[data-testid="stWidgetLabel"] p {{color:{TINTA2} !important;}}
[data-baseweb="select"] > div, [data-baseweb="input"], [data-baseweb="input"] > div, [data-baseweb="base-input"],
.stTextInput input, .stNumberInput input, [data-baseweb="textarea"] textarea {{background:{CAMPO} !important; color:{TINTA} !important;
    border-color:{BORDA_IN} !important;}}
[data-baseweb="select"] input, [data-baseweb="select"] span, [data-baseweb="select"] div {{color:{TINTA};}}
[data-baseweb="select"] svg, [data-testid="stNumberInput"] svg {{fill:{TINTA2}; color:{TINTA2};}}
[data-baseweb="popover"] > div, [data-baseweb="popover"] ul, [data-baseweb="menu"], [role="listbox"] {{background:{CARTAO} !important; color:{TINTA} !important;}}
[data-baseweb="popover"] li, [role="option"] {{color:{TINTA} !important; background:transparent;}}
[data-baseweb="popover"] li:hover, [role="option"]:hover, [role="option"][aria-selected="true"], [role="option"][data-focused] {{background:{REALCE} !important;}}
[data-testid="stSelectbox"] [role="group"], [data-testid="stMultiSelect"] [role="group"],
[data-testid="stNumberInputContainer"], [data-testid="stTextInputRootElement"] {{background:{CAMPO} !important;
    border-color:{BORDA_IN} !important; color:{TINTA};}}
[data-testid="stSelectbox"] input, [data-testid="stMultiSelect"] input, [data-testid="stNumberInput"] input,
[data-testid="stTextInput"] input {{background:transparent !important; color:{TINTA} !important;}}
[data-testid="stSelectbox"] [role="group"] *, [data-testid="stNumberInputContainer"] * {{color:{TINTA};}}
[data-testid="stSelectbox"] svg, [data-testid="stMultiSelect"] svg {{color:{TINTA2}; fill:{TINTA2};}}
[data-testid="stSelectboxVirtualDropdown"], [data-testid="stMultiSelectDropdown"] {{background:{CARTAO} !important;
    color:{TINTA} !important; border:1px solid {BORDA}; box-shadow:0 12px 32px rgba(0,0,0,.45);}}
[data-testid="stSelectboxVirtualDropdown"] *, [data-testid="stMultiSelectDropdown"] * {{color:{TINTA};}}
[data-testid="stNumberInput"] button {{background:{CAMPO}; color:{TINTA2}; border-color:{BORDA_IN};}}
.stButton button[kind="secondary"], .stDownloadButton button, [data-testid="stBaseButton-secondary"] {{background:{CAMPO}; color:{TINTA};
    border-color:{BORDA_IN};}}
[data-testid="stButtonGroup"] button {{background:{CAMPO}; color:{TINTA2}; border-color:{BORDA_IN};}}
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[kind*="Active"] {{background:rgba(42,120,214,.22); color:#cfe2ff; border-color:#3d6fb8;}}
[data-testid="stExpander"] details {{background:transparent; border-color:{BORDA};}}
[data-testid="stDialog"] [role="dialog"] {{background:{CARTAO} !important; color:{TINTA};}}
[data-testid="stDialog"] [role="dialog"] button[aria-label="Close"] svg {{fill:{TINTA2};}}
[data-testid="stFileUploaderDropzone"] {{background:{CAMPO}; border-color:{BORDA_IN}; color:{TINTA2};}}
[data-testid="stFileUploaderDropzone"] span, [data-testid="stFileUploaderDropzone"] small {{color:{TINTA2};}}
[data-testid="stAlert"] {{color:{TINTA};}}
[data-testid="stAlert"] p {{color:{TINTA} !important;}}
[data-testid="stTooltipIcon"] svg, [data-testid="stTooltipHoverTarget"] svg {{color:{CINZA}; stroke:{CINZA};}}
[data-testid="stSliderTickBar"], [data-testid="stSliderTickBarMin"], [data-testid="stSliderTickBarMax"] {{color:{CINZA};}}
/* tabelas do Streamlit (desenhadas em canvas): inversão de cores para combinar com o fundo escuro */
[data-testid="stDataFrame"] canvas, [data-testid="stDataFrameResizable"] canvas {{filter:invert(.9) hue-rotate(180deg) brightness(1.05);}}
[data-testid="stDataFrame"], [data-testid="stDataFrameResizable"] {{border-radius:10px; overflow:hidden;}}
.pg {{background:linear-gradient(180deg,#17223b,#131c31) !important; border-color:rgba(90,152,230,.16) !important;}}
.leitura {{background:linear-gradient(90deg,#16213a,#131c31) !important; color:{TINTA2};}}
.leitura b {{color:{TINTA};}}
""" if ESCURO else "") + """</style>""", unsafe_allow_html=True)

# ============================================================ dados
ARQ_BASE = os.path.join("dados", "tv_mensal.csv")
ARQ_PAR = "parametros_tv.json"
PASTA_RODADAS = os.path.join("dados", "rodadas")
PASTA_RODADAS_BANCO = "cache_rodadas"          # cópia local das rodadas guardadas no banco (o leitor trabalha com arquivos)


def rodadas_disponiveis():
    """Planilhas de resultado em dados/rodadas/ e também soltas em dados/ (rodada_*.xlsx ou resultado_*.xlsx)."""
    if _banco_ativo():
        arqs = banco.rodadas_para_pasta(PASTA_RODADAS_BANCO)
    else:
        arqs = glob.glob(os.path.join(PASTA_RODADAS, "*.xlsx"))
        arqs += [a for a in glob.glob(os.path.join("dados", "*.xlsx"))
                 if os.path.basename(a).lower().startswith(("rodada", "resultado"))]
    return sorted({a for a in arqs if not os.path.basename(a).startswith("~$") and "diario" not in os.path.basename(a).lower()},
                  reverse=True)


def caminho_rodada(nome):
    return next((a for a in rodadas_disponiveis() if os.path.basename(a) == nome), os.path.join(PASTA_RODADAS, nome))


def _assinatura():
    if _banco_ativo():
        return ("banco",) + banco.assinatura(["tv_audiencia_mensal", "tv_rodadas", "painel_parametros"])
    arqs = [ARQ_BASE, ARQ_PAR, "tv.py"] + rodadas_disponiveis()
    return tuple(sorted((a, os.path.getmtime(a), os.path.getsize(a)) for a in arqs if os.path.exists(a)))


@st.cache_data
def carregar(assinatura=None):
    if _banco_ativo():
        par = banco.parametros("tv", estrito=True)
        # banco de dados da empresa: a aplicação de carga da TI grava a audiência; rodadas e parâmetros podem vir do painel
        base = banco.ler("tv_audiencia_mensal").reindex(columns=tv.COLUNAS)
        base["mes"] = pd.to_datetime(base["mes"])
        base["valor"] = pd.to_numeric(base["valor"], errors="coerce")
    else:                                   # só na demonstração: arquivos fictícios gerados em demo_runtime/
        par = json.load(open(ARQ_PAR, encoding="utf-8")) if os.path.exists(ARQ_PAR) else {}
        base = tv.ler_base(ARQ_BASE) if os.path.exists(ARQ_BASE) else pd.DataFrame(columns=tv.COLUNAS)
    rods = {}
    for a in rodadas_disponiveis():
        try:
            rods[os.path.basename(a)] = _so_programas(tv.ler_resultado(a))
        except Exception as ex:          # uma rodada com problema não derruba o painel
            rods[os.path.basename(a)] = {"erro": str(ex)}
    return base, par, rods


def _so_programas(rod):
    """Tira da rodada do modelo mensal as linhas das faixas (6h e 7h às 24h): elas vêm do modelo diário."""
    faixas = {"6h às 24h", "7h às 24h"}
    out = {}
    for k, v in rod.items():
        if isinstance(v, pd.DataFrame) and len(v):
            if isinstance(v.index, pd.MultiIndex):
                v = v[~v.index.get_level_values(0).isin(faixas)]
            elif v.index.isin(faixas).any():
                v = v[~v.index.isin(faixas)]
            if "programa" in v.columns:
                v = v[~v["programa"].isin(faixas)]
        out[k] = v
    return out


def _nao_disponivel(motivo):
    """Sem banco de dados: o painel avisa e para. Nunca volta para arquivos locais (a pasta dados/ não vai ao repositório)."""
    st.error("**Não disponível.** Os dados do painel não puderam ser carregados do banco de dados. "
             "Tente novamente em alguns minutos; se continuar, avise a TI.")
    st.caption(f"Detalhe técnico: {motivo}")
    st.stop()


if not MODO_DEMO and not banco.ativo():
    _nao_disponivel("conexão com o banco não configurada (variável PAINEL_DB_URL)")
try:
    BASE, PAR, RODADAS = carregar(_assinatura())
except Exception as _ex:
    if MODO_DEMO:
        raise
    _nao_disponivel(f"falha ao ler o banco ({_ex.__class__.__name__})")
_mes_max = pd.to_datetime(BASE["mes"]).max() if len(BASE) else None
_validas = {k: v for k, v in RODADAS.items() if "erro" not in v}
_ord = sorted(_validas, key=lambda k: _validas[k]["meta"]["corte"] or pd.Timestamp(0), reverse=True)
ATIVA = PAR.get("rodada_ativa") if PAR.get("rodada_ativa") in _validas else (_ord[0] if _ord else None)
R = _validas.get(ATIVA)                       # rodada do modelo mensal: só programas (as faixas vêm do modelo diário)
META = R["meta"] if R else {}
ANO = META.get("ano") or (int(_mes_max.year) if _mes_max is not None and pd.notna(_mes_max) else pd.Timestamp.today().year)
CORTE = META.get("corte")
REST = META.get("meses_rest", "")
ANT = META.get("anterior", "rodada anterior")


# =================================================================================== MODELO DIÁRIO (por faixa)
PASTA_DIARIAS = os.path.join("dados", "rodadas_diarias")


def arquivos_rodadas_diarias():
    if _banco_ativo():
        return [a for a in banco.rodadas_para_pasta(PASTA_RODADAS_BANCO) if "diario" in os.path.basename(a).lower()]
    return diario.arquivos_diarios([PASTA_DIARIAS, "dados"])


@st.cache_data(show_spinner=False)
def carregar_diarias(assinatura=None):
    return diario.carregar_rodadas(arquivos_rodadas_diarias())


def _assinatura_diarias():
    if _banco_ativo():
        return ("banco",) + banco.assinatura(["tv_rodadas"])
    return tuple(sorted((a, os.path.getmtime(a), os.path.getsize(a)) for a in arquivos_rodadas_diarias()))


def _corte_diario(faixa):
    """Data de corte da rodada mais recente do modelo diário da faixa (None se não houver)."""
    try:
        lista = carregar_diarias(_assinatura_diarias())[0].get(faixa, [])
    except Exception:
        return None
    return lista[0]["corte"] if lista else None


# ============================================================ formatação e componentes
def br(v, casas=2):
    if v is None or pd.isna(v):
        return "–"
    s = f"{v:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def sinal(v, casas=2):
    return ("+" if v is not None and pd.notna(v) and v > 0 else "") + br(v, casas)


def rot_mes(d, ano=True):
    d = pd.Timestamp(d)
    return f"{MESES[d.month - 1]}/{str(d.year)[2:]}" if ano else MESES[d.month - 1]


def dpp(v):
    """Variação de probabilidade em pontos percentuais."""
    if v is None or pd.isna(v):
        return ""
    if abs(v) < 0.5:
        return "estável"
    return f"{'+' if v > 0 else '−'}{br(abs(v), 1)} p.p."


def layout(fig, h=290, legenda=False):
    fig.update_layout(template="none", height=h, margin=dict(l=6, r=10, t=6 if not legenda else 30, b=6),
                      paper_bgcolor=CARTAO, plot_bgcolor=CARTAO, separators=",.",
                      font=dict(family=FONTE_TXT, size=12, color=TINTA2), showlegend=legenda,
                      legend=dict(orientation="h", x=0, y=1.02, yanchor="bottom", font=dict(size=11), title_text=""),
                      hoverlabel=dict(bgcolor=CARTAO, bordercolor=BORDA, font=dict(family=FONTE_TXT, size=12, color=TINTA)),
                      bargap=0.28, barcornerradius=4, dragmode=False,
                      transition=dict(duration=450, easing="cubic-in-out"))
    fig.update_xaxes(showgrid=False, linecolor=EIXO, ticks="", tickfont=dict(size=11), automargin=True, title_text="")
    fig.update_yaxes(gridcolor=GRADE, zeroline=False, linecolor="rgba(0,0,0,0)", tickfont=dict(size=11), automargin=True,
                     title_text="", tickformat=",.1f")
    return fig


CFG = {"displayModeBar": False}
_n_card = [0]


def cartao(titulo, sub=""):
    _n_card[0] += 1
    st.session_state["_card_titulo"], st.session_state["_card_sub"] = _sem_tags(titulo), _sem_tags(sub)
    c = st.container(border=True, key=f"card{_n_card[0]}")
    c.markdown(f'<div class="vt">{titulo}</div>' + (f'<div class="vs">{sub}</div>' if sub else ""), unsafe_allow_html=True)
    return c


def _sem_tags(t):
    import re
    return re.sub(r"<[^>]+>", "", str(t)).replace('"', "")


def sparkline(vals, cor, larg=120, alt=30):
    """Minigráfico em SVG (últimos meses), com área suave e o último ponto destacado (o mesmo do painel de rádio)."""
    v = [float(x) for x in vals if x is not None and pd.notna(x)]
    if len(v) < 3:
        return ""
    lo, hi = min(v), max(v)
    amp = (hi - lo) or 1
    pts = [(i / (len(v) - 1) * (larg - 6) + 3, alt - 4 - (x - lo) / amp * (alt - 8)) for i, x in enumerate(v)]
    linha = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"3,{alt} " + linha + f" {pts[-1][0]:.1f},{alt}"
    gid = f"g{abs(hash((tuple(v), cor))) % 10**8}"
    return (f'<svg class="spark" viewBox="0 0 {larg} {alt}" preserveAspectRatio="none" aria-hidden="true">'
            f'<defs><linearGradient id="{gid}" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="{cor}" stop-opacity=".28"/>'
            f'<stop offset="1" stop-color="{cor}" stop-opacity="0"/></linearGradient></defs>'
            f'<polygon points="{area}" fill="url(#{gid})"/><polyline points="{linha}" fill="none" stroke="{cor}" stroke-width="1.8" '
            f'stroke-linejoin="round" stroke-linecap="round"/><circle cx="{pts[-1][0]:.1f}" cy="{pts[-1][1]:.1f}" r="2.8" fill="{cor}"/></svg>')


def kpis(lista):
    """Cartões: (título, valor, descrição, cor[, valores da minilinha])."""
    itens = [(tuple(x) + (None,))[:5] for x in lista]
    if isinstance(st.session_state.get("_kpis_run"), list):
        st.session_state["_kpis_run"].append({"aba": st.session_state.get("_aba_atual", ""),
                                              "cartoes": [(_sem_tags(t), _sem_tags(v), _sem_tags(d), c) for t, v, d, c, _ in itens]})
    st.markdown('<div class="kpis">' + "".join(
        f'<div class="kpi" style="--c:{c}"><div class="t">{t}</div><div class="v">{v}</div>'
        + (sparkline(sp, c) if sp is not None else "") +
        f'<div class="d" title="{_sem_tags(d)}">{d}</div></div>' for t, v, d, c, sp in itens) + "</div>", unsafe_allow_html=True)


def tabela_html(df, numericas=None, destaque=None, indice=True):
    """DataFrame -> tabela no padrão do painel (classe rk), no lugar das tabelas cruas do Streamlit."""
    numericas = set(numericas if numericas is not None else [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])])
    def cel(c, v):
        if v is None or (isinstance(v, float) and pd.isna(v)) or v == "":
            return "<td class='n vazio'>–</td>" if c in numericas else "<td class='vazio'>–</td>"
        if isinstance(v, (bool, np.bool_)):
            txt = "sim" if v else "não"
        elif isinstance(v, (int, np.integer)):
            txt = str(v)
        elif isinstance(v, (float, np.floating)):
            txt = br(v)
        else:
            txt = html_esc(str(v))
        estilo = f" style='{destaque(c, v)}'" if destaque else ""
        return f"<td class='n'{estilo}>{txt}</td>" if c in numericas else f"<td{estilo}>{txt}</td>"
    cab = (f"<th>{html_esc(str(df.index.name or ''))}</th>" if indice else "") + "".join(f"<th class='n'>{html_esc(str(c))}</th>" if c in numericas
                                                     else f"<th>{html_esc(str(c))}</th>" for c in df.columns)
    linhas = "".join("<tr>" + (f"<td><b>{html_esc(str(i))}</b></td>" if indice else "") +
                     "".join(cel(c, r[c]) for c in df.columns) + "</tr>" for i, r in df.iterrows())
    st.markdown(f"<div style='overflow-x:auto'><table class='rk'><tr>{cab}</tr>{linhas}</table></div>", unsafe_allow_html=True)


def html_esc(t):
    from html import escape
    return escape(t)


def sem_html(s):
    return f'<span style="color:{COR_SEM.get(s, CINZA)}; font-weight:600">{s}</span>'


def _rodar_js(html):
    if hasattr(st, "iframe"):
        st.iframe(html, height=1)
    else:
        import streamlit.components.v1 as components
        components.html(html, height=0)

_EFEITOS_JS = r"""
(function () {
  const P = window, D = document;
  if (P.__efeitosPainel) return;
  P.__efeitosPainel = true;
  // 0) modo claro/escuro: o botão é do próprio Streamlit; aqui o navegador só lembra a última escolha
  D.addEventListener("click", ev => {
    const b = ev.target.closest(".st-key-tema_btn button");
    if (b) { try { P.localStorage.setItem("painelTema", b.textContent.includes("escuro") ? "escuro" : "claro"); } catch (e) {} }
  }, true);
  (function lembra(n) {
    const b = D.querySelector(".st-key-tema_btn button");
    if (!b) { if (n < 60) setTimeout(() => lembra(n + 1), 200); return; }
    let salvo = null;
    try { salvo = P.localStorage.getItem("painelTema"); } catch (e) { return; }
    const atual = b.textContent.includes("escuro") ? "claro" : "escuro";
    if (salvo && salvo !== atual && !/[?&]tema=/.test(P.location.search)) b.click();
  })(0);
  // 1) barras novas entram em sequência: atraso por série e por posição
  function escalona(raiz) {
    raiz.querySelectorAll(".js-plotly-plot .barlayer .trace").forEach((tr, k) => {
      tr.querySelectorAll(".point").forEach((g, i) => {
        if (!g.dataset.anim) { g.dataset.anim = 1; g.style.setProperty("--d", Math.min(k * 110 + i * 22, 900) + "ms"); }
      });
    });
  }
  // 2) números dos cartões contam até o valor (e de um valor ao outro quando o filtro muda)
  const ultimo = {};
  function parse(t) {
    const m = t.trim().match(/^([+\-−]?)([\d.]+)(?:,(\d+))?(.*)$/);
    if (!m || /\d/.test(m[4])) return null;       // datas e textos como 30/09/2026 não contam
    const casas = m[3] ? m[3].length : 0;
    const v = parseFloat(m[2].replace(/\./g, "") + (m[3] ? "." + m[3] : ""));
    return {sinal: m[1], v: (m[1] === "-" || m[1] === "−") ? -v : v, casas, suf: m[4], mil: m[2].includes(".") || v >= 1000};
  }
  function fmt(x, n) {
    const neg = x < 0, a = Math.abs(x);
    let [i, d] = a.toFixed(n.casas).split(".");
    if (n.mil || a >= 1000) i = i.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    const s = neg ? (n.sinal === "−" ? "−" : "-") : (n.sinal === "+" ? "+" : "");
    return s + i + (d ? "," + d : "") + n.suf;
  }
  function conta(el) {
    if (el.dataset.contado === el.textContent) return;
    const alvo = el.textContent, n = parse(alvo);
    const chave = (el.closest(".kpi")?.querySelector(".t")?.textContent || el.closest("[data-m]")?.dataset.m || "") + "|" + n?.suf
                  + "|" + (el.classList.contains("gv") ? "anel" : el.closest(".gf") ? "fecha" : "kpi");
    if (!n) { el.dataset.contado = alvo; return; }
    const de = ultimo[chave] !== undefined ? ultimo[chave] : 0;
    ultimo[chave] = n.v;
    if (de === n.v) { el.dataset.contado = alvo; return; }
    const t0 = performance.now(), dur = 900;
    el.classList.add("contando");
    function passo(t) {
      const f = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - f, 3);
      el.textContent = f < 1 ? fmt(de + (n.v - de) * e, n) : alvo;
      el.dataset.contado = el.textContent;
      if (f < 1) requestAnimationFrame(passo); else el.classList.remove("contando");
    }
    requestAnimationFrame(passo);
  }
  function varre(raiz) {
    escalona(raiz);
    raiz.querySelectorAll(".kpi .v, .anel .gv, .gtxt .gf > b, .fu-hero .pv, .fu-partida .fv").forEach(conta);
  }
  new MutationObserver(ms => {
    for (const m of ms) for (const n of m.addedNodes) if (n.nodeType === 1) varre(n.closest ? (n.closest(".js-plotly-plot") || n) : n);
    ms.forEach(m => { if (m.type === "characterData" && m.target.parentElement?.matches(".kpi .v, .anel .gv, .gtxt .gf > b, .fu-hero .pv, .fu-partida .fv")) conta(m.target.parentElement); });
  }).observe(D.body, {childList: true, subtree: true, characterData: true});
  varre(D);

  // ---- cabeçalho: sinal de transmissão (arcos saindo de uma antena) e varredura de tela, bem lentos
  const calmo = P.matchMedia && P.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function sinal() {
    const topo = D.querySelector(".st-key-topo");
    if (!topo) { setTimeout(sinal, 400); return; }
    if (topo.querySelector("canvas.sinal")) return;
    const c = D.createElement("canvas");
    c.className = "sinal";
    topo.prepend(c);
    const ctx = c.getContext("2d");
    let t = 0;
    function desenha() {
      if (!c.isConnected) { setTimeout(sinal, 400); return; }
      const w = c.clientWidth, h = c.clientHeight, dpr = P.devicePixelRatio || 1;
      if (c.width !== w * dpr || c.height !== h * dpr) { c.width = w * dpr; c.height = h * dpr; }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const ax = w * .55, ay = h * .5;                      // a antena fica no meio, entre o título e os botões
      for (let k = 0; k < 5; k++) {                          // arcos que nascem na antena e se afastam devagar
        const fase = ((t * .045) + k / 5) % 1, r = 14 + fase * w * .5, alfa = .16 * (1 - fase);
        ctx.beginPath();
        ctx.arc(ax, ay, r, -Math.PI * .22, Math.PI * .22);
        ctx.strokeStyle = `rgba(120,200,255,${alfa})`; ctx.lineWidth = 1.4; ctx.stroke();
        ctx.beginPath();
        ctx.arc(ax, ay, r, Math.PI * .78, Math.PI * 1.22);
        ctx.strokeStyle = `rgba(160,140,255,${alfa})`; ctx.stroke();
      }
      ctx.fillStyle = "rgba(120,200,255,.35)";               // a antena: um ponto que pulsa
      ctx.beginPath(); ctx.arc(ax, ay, 2.2 + Math.sin(t * .8) * .6, 0, Math.PI * 2); ctx.fill();
      const yv = ((t * 7) % (h + 40)) - 20;                  // varredura horizontal de tela
      const g = ctx.createLinearGradient(0, yv - 14, 0, yv + 14);
      g.addColorStop(0, "rgba(255,255,255,0)"); g.addColorStop(.5, "rgba(255,255,255,.05)"); g.addColorStop(1, "rgba(255,255,255,0)");
      ctx.fillStyle = g; ctx.fillRect(0, yv - 14, w, 28);
      ctx.fillStyle = "rgba(255,255,255,.018)";              // linhas de tela, bem leves
      for (let y = 0; y < h; y += 3) ctx.fillRect(0, y, w, 1);
      if (!D.hidden) t += .012;
      if (!calmo) requestAnimationFrame(desenha);
    }
    desenha();
  }
  sinal();
})();
"""
_rodar_js("<script>const D = window.parent.document; if (!window.parent.__efeitosPainel) { const s = D.createElement('script'); "
          "s.textContent = " + json.dumps(_EFEITOS_JS) + "; D.head.appendChild(s); }</script>")

_MENU_JS = r"""
(function () {
  const P = window, D = document;
  if (P.__menuPainel) return;
  P.__menuPainel = true;
  const rolagem = () => D.querySelector('[data-testid="stMain"]') || D.querySelector("section.main") || D.scrollingElement;
  D.addEventListener("click", ev => {
    const a = ev.target.closest("a[data-sec], a[data-menu], a[data-topo]");
    if (!a) return;
    ev.preventDefault();
    if (a.dataset.topo) { const m = rolagem(); if (m) m.scrollTo({top: 0, behavior: "smooth"}); return; }
    if (a.dataset.sec) { const el = D.getElementById(a.dataset.sec); if (el) el.scrollIntoView({behavior: "smooth", block: "start"}); return; }
    const alvo = [...D.querySelectorAll(".st-key-notas details")].find(d => (d.querySelector("summary")?.textContent || "").includes(a.dataset.menu));
    if (!alvo) return;
    if (!alvo.open) alvo.querySelector("summary").click();
    setTimeout(() => alvo.scrollIntoView({behavior: "smooth", block: "start"}), 160);
  }, true);
  (function liga(n) {
    const m = rolagem();
    if (!m || m === D.scrollingElement) { if (n < 50) setTimeout(() => liga(n + 1), 200); return; }
    m.addEventListener("scroll", () => D.body.classList.toggle("rolou", m.scrollTop > 500), {passive: true});
  })(0);
})();
"""
_rodar_js("<script>const D = window.parent.document; if (!window.parent.__menuPainel) { const s = D.createElement('script'); "
          "s.textContent = " + json.dumps(_MENU_JS) + "; D.head.appendChild(s); }</script>")


NOME_P = {tv.FAIXA: "TV Bahia (6h às 24h)", tv.FAIXA_7: "TV Bahia (7h às 24h)"}


def nome_p(p):
    return NOME_P.get(p, p)


def serie(prog, met):
    return tv.serie(BASE, prog, met)


def linha(prog, met):
    """Linha da rodada ativa para a série (programa, métrica)."""
    try:
        return R["fech"].loc[(prog, met)]
    except (KeyError, TypeError):
        return None


def mensal_proj(prog, met):
    if not R:
        return pd.DataFrame()
    m = R["mensal"]
    return m[(m["programa"] == prog) & (m["metrica"] == met)].set_index("mes").sort_index()


def metas_bi(prog, met):
    d = PAR.get("metas_mensais_bi", {}).get(f"{prog}|{met}", {})
    return pd.Series({pd.Timestamp(k + "-01"): v for k, v in d.items()}, dtype=float).sort_index()



# ============================================================ navegação mais fluida (menu, abas fixas, índice, voltar ao topo)
st.markdown(f"""<style>
html, [data-testid="stMain"] {{scroll-behavior:smooth;}}
.st-key-aba_tv > div:first-of-type > [role="tablist"] {{position:sticky !important; top:0; z-index:90; background:{CARTAO} !important;
    margin-bottom:12px !important; box-shadow:0 1px 0 {BORDA}, 0 8px 14px -10px rgba(0,0,0,.28);}}
.secao {{scroll-margin-top:62px;}}
.fx-rot {{font-size:.74rem; font-weight:600; color:{TINTA2}; text-transform:uppercase; letter-spacing:.5px; white-space:nowrap;}}
.menu-cab {{display:flex; flex-wrap:wrap; justify-content:flex-end; gap:6px;}}
.menu-cab a, .indice a {{display:inline-block; padding:3px 11px; border-radius:999px; font-size:.76rem; text-decoration:none !important;
    color:{TINTA2} !important; background:{CARTAO}; border:1px solid {BORDA}; white-space:nowrap; transition:background .15s, border-color .15s, color .15s;}}
.menu-cab a:hover, .indice a:hover {{border-color:{AZUL}; color:{AZUL} !important; background:color-mix(in srgb, {AZUL} 8%, {CARTAO});}}
.indice {{display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin:0 0 4px;}}
.indice > span {{font-size:.7rem; font-weight:600; text-transform:uppercase; letter-spacing:.5px; color:{CINZA}; margin-right:2px;}}
.demo {{margin:6px 0 4px !important; padding:4px 12px !important; font-size:.74rem !important; border-radius:8px !important;}}
.voltar-topo {{position:fixed; right:18px; bottom:18px; z-index:1000200; padding:7px 14px; border-radius:999px; font-size:.78rem;
    font-weight:600; text-decoration:none !important; color:#fff !important; background:{AZUL}; box-shadow:0 6px 18px rgba(0,0,0,.28);
    opacity:0; transform:translateY(10px); pointer-events:none; transition:opacity .2s, transform .2s;}}
body.rolou .voltar-topo {{opacity:.95; transform:none; pointer-events:auto;}}
.kpi .d {{line-height:1.5;}}
</style>""", unsafe_allow_html=True)

# ============================================================ cabeçalho
_ult_mes = BASE["mes"].max() if len(BASE) else None
with st.container(key="topo"):
    _fx_cab = st.session_state.get("faixa_ref") or tv.FAIXA
    _corte_cab = _corte_diario(_fx_cab)
    _c = st.columns([5.6, 2.5, 1.15, 1.15], vertical_alignment="center", gap="small")
    _c[0].markdown(f"""<div class="marca"><img class="logo" alt="Rede Bahia" src="data:image/png;base64,{LOGO_B64}">
<div class="sep"></div><div><h1>Painel de Audiência · TV <span class="tela" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i><i></i><i></i><b></b></span></h1>
<div class="sub">Globo · TV Bahia · Faixa 6h às 24h e programas locais · TT Domicílios · Grande Salvador · Kantar IBOPE (Instar)</div></div></div>""",
                   unsafe_allow_html=True)
    _c[1].markdown(f"""<div class="meta"><span class="vivo"></span>Dados mensais até <b>{rot_mes(_ult_mes) if _ult_mes is not None else '–'}</b><br>
Projeção · faixa {_fx_cab[:2]}: <b>{f"{_corte_cab:%d/%m}" if _corte_cab is not None else "–"}</b> · programas: <b>{f"{CORTE:%d/%m}" if CORTE is not None else "–"}</b></div>""",
                   unsafe_allow_html=True)
    _c[2].button("📄 Exportar PDF", key="pdf_btn", on_click=lambda: st.session_state.update(_abrir_pdf=True))
    _c[3].button("☀️ Modo claro" if ESCURO else "🌙 Modo escuro", key="tema_btn", on_click=_troca_tema)
if PAR.get("demo"):
    st.markdown('<div class="demo">🧪 <b>Ambiente de demonstração.</b> Todos os números são <b>fictícios</b> e não representam a '
                'audiência real; as concorrentes têm nomes inventados.</div>', unsafe_allow_html=True)
st.markdown('<a class="voltar-topo" href="#" data-topo="1" title="Voltar ao topo">↑ Topo</a>', unsafe_allow_html=True)
# (1) no modo escuro, os gráficos usam só as cores do painel; (2) cada gráfico desenhado fica registrado na sessão,
# com o título do cartão, para o relatório em PDF; (3) cada gráfico ganha o botão de expandir. Tudo é lido da sessão de
# cada pessoa. A função é instalada de novo A CADA EXECUÇÃO: quando o código é atualizado sem reiniciar o servidor
# (Streamlit Cloud, publicação do Labs), a versão nova passa a valer na hora. Só a original do Streamlit é guardada uma vez.
if not hasattr(st, "_plotly_original"):
    st._plotly_original = st.plotly_chart

def _plotly_tema(fig, *a, **k):
    ss_ = st.session_state
    if ss_.get("tema_escuro"):
        k.setdefault("theme", None)
    chave = str(k.get("key", ""))
    if chave and not chave.startswith("dlg_") and isinstance(ss_.get("_graf_run"), list):
        ss_["_graf_run"].append({"chave": chave, "titulo": ss_.get("_card_titulo", ""), "sub": ss_.get("_card_sub", ""),
                                 "aba": ss_.get("_aba_atual", ""), "fig": fig})
    saida = st._plotly_original(fig, *a, **k)
    # no futebol, só os dois de concorrência têm o botão (os outros já são grandes ou têm o próprio detalhe)
    expande = chave not in ("v_curva", "v_calor") and (not chave.startswith("fu_") or chave in ("fu_conc", "fu_vant"))
    if chave and not chave.startswith("dlg_") and expande and not ss_.get("_em_dialogo"):
        st.button("", icon=":material/open_in_full:", key=f"zoom_{chave}",
                  on_click=lambda c=chave: ss_.update(_zoom=c))           # o canto do cartão (CSS .st-key-zoom_*)
    return saida
st.plotly_chart = _plotly_tema
st.session_state["_graf_run"] = []
st.session_state["_kpis_run"] = []

# ---- visualizações da tela inicial: as padrão já vêm marcadas; as extras entram pelo rodapé (🧩 Visualizações)
VIS_PADRAO = {"alertas": "Alertas (o que saiu do padrão)", "resumo": "Resumo em frases", "evolucao": "Evolução (barras)", "desempenho": "Desempenho do último mês (tabela)", "anual": "Média anual",
              "curva": "Curva do ano", "calor": "Mapa de calor", "comparativo": "Comparativo em linhas"}
VIS_EXTRA = {"outra": "A outra métrica (audiência ↔ share)", "yoy": "Variação vs mesmo mês do ano anterior",
             "mm": "Variação vs mês anterior", "tendencia": "Tendência: média móvel de 12 meses",
             "indice": "Índice vs TV Bahia (6h às 24h)", "ranking": "Ranking dos programas no último mês",
             "sazonal": "Sazonalidade por mês (caixas)"}
VIS_TODAS = {**VIS_PADRAO, **VIS_EXTRA}
if "vis_sel" not in st.session_state:
    _q = st.query_params.get("vis")
    st.session_state["vis_sel"] = [v for v in _q.split(",") if v in VIS_TODAS] if _q else list(VIS_PADRAO)


def mostra(codigo):
    return codigo in st.session_state.get("vis_sel", list(VIS_PADRAO))


def _guarda_vis():
    sel_ = st.session_state.get("vis_w") or []
    st.session_state["vis_sel"] = list(sel_)
    if sorted(sel_) == sorted(VIS_PADRAO):
        st.query_params.pop("vis", None)
    else:
        st.query_params["vis"] = ",".join(sel_)


def faixa_atual():
    return st.session_state.get("faixa_ref") or tv.FAIXA


_fx = st.columns([0.8, 2.4, 5.2], vertical_alignment="center")
_fx[0].markdown('<div class="fx-rot" title="O único lugar onde se escolhe a faixa: a Visão geral mostra a faixa escolhida junto com os '
                'programas, e as Projeções mostram o modelo diário dessa faixa.">Faixa horária</div>', unsafe_allow_html=True)
_fx[1].segmented_control("Faixa horária de referência", diario.FAIXAS, default=tv.FAIXA, key="faixa_ref", label_visibility="collapsed",
                         help="O único lugar onde se escolhe a faixa: a Visão geral mostra a faixa escolhida junto com os "
                              "programas, e as Projeções mostram o modelo diário dessa faixa.")
_menu = [("❓ Como usar", "Como usar este painel"), ("🧩 Visualizações", "Visualizações da tela inicial"),
         ("⚙ Atualizar dados", "Atualizar dados")]
if MODO_DEMO or pode_gravar():
    _menu.append(("📈 Uso", "Uso dos painéis"))
_menu.append(("ⓘ Notas", "Notas metodológicas"))
_fx[2].markdown('<div class="menu-cab">' + "".join(f'<a href="#" data-menu="{html_esc(alvo)}">{html_esc(rot)}</a>' for rot, alvo in _menu)
                + '</div>', unsafe_allow_html=True)
_desat = _modulos_desatualizados()
if _desat and st.session_state.get("_aviso_mod_fechado") != tuple(_desat):
    # o aviso pode ser fechado (vale até fechar o navegador; volta se a lista de arquivos mudar)
    _av = st.columns([30, 1], vertical_alignment="center")
    _av[0].warning("**Arquivos de versões diferentes.** Estes arquivos não são da mesma entrega do streamlit_app.py e podem "
                   "fazer partes do painel falharem: " + ", ".join(_desat) + f". Suba os arquivos da entrega {VERSAO_MODULOS} juntos.")
    if _av[1].button("✕", key="fechar_aviso_mod", help="Fechar este aviso"):
        st.session_state["_aviso_mod_fechado"] = tuple(_desat)
        st.rerun()
ABAS = ["Visão geral", "Projeções e metas", "Programas", "Minuto a minuto", "Concorrência", "Demográfico", "Futebol"]
paginas = st.tabs(ABAS, key="aba_tv", on_change="rerun")
ABA_ATIVA = st.session_state.get("aba_tv") or "Visão geral"
# velocidade: só a aba aberta é calculada. Todas são calculadas quando alguém pede o PDF (o relatório precisa dos gráficos
# de todas) e nos testes automáticos (PAINEL_TODAS_ABAS=1).
TODAS_AS_ABAS = bool(st.session_state.get("_abrir_pdf")) or os.environ.get("PAINEL_TODAS_ABAS") == "1"


def _calcula(nome):
    return TODAS_AS_ABAS or ABA_ATIVA == nome


if not st.session_state.get("_uso_sessao"):                   # registro de uso: uma sessão e cada aba aberta
    st.session_state["_uso_sessao"] = True
    _usa("sessao")
if st.session_state.get("_uso_aba") != ABA_ATIVA:
    st.session_state["_uso_aba"] = ABA_ATIVA
    _usa("aba", ABA_ATIVA)


def _remonta(nome):
    """O conteúdo da aba é recriado quando ela passa a ser a aberta: os gráficos nascem visíveis, com a largura certa
    (gráficos criados numa aba escondida ficam com a largura padrão do Plotly, 700 px, e cortavam à direita)."""
    slug = {"Visão geral": "visao", "Projeções e metas": "projecoes", "Concorrência": "concorrencia", "Futebol": "futebol",
            "Programas": "programas", "Minuto a minuto": "minuto", "Demográfico": "demografico"}[nome]
    return st.container(key=f"aba_{slug}_{'aberta' if ABA_ATIVA == nome else 'fundo'}")


# =================================================================================== PÁGINA 1 · VISÃO GERAL
def _nome_curto(prog, met):
    return f"{prog} ({'aud.' if met == 'Audiência' else 'share'})"


def _agrupa(series):
    """Junta as duas métricas de um programa quando as duas estão no mesmo grupo: 'BATV' em vez de 'BATV (aud.), BATV (share)'."""
    por_prog = {}
    for p, m in series:
        por_prog.setdefault(p, []).append(m)
    return [p if len(ms) == 2 else _nome_curto(p, ms[0]) for p, ms in por_prog.items()]


def _lista(nomes):
    return ", ".join(nomes[:-1]) + " e " + nomes[-1] if len(nomes) > 1 else (nomes[0] if nomes else "nenhuma")


_SECOES = []                                   # seções da aba que está sendo desenhada (alimenta o índice "Ir para")


def _slug_aba(nome):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(nome or "x")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", t) or "x"


def secao(num, titulo, sub=""):
    _SECOES.append((num, titulo))
    sid = f"sec-{_slug_aba(st.session_state.get('_aba_atual', ''))}-{len(_SECOES)}"
    st.markdown(f'<div class="secao" id="{sid}"><div class="num">{num}</div><div><div class="st">{titulo}</div>'
                f'{f"<div class=ss>{sub}</div>" if sub else ""}</div><div class="linha"></div></div>', unsafe_allow_html=True)


def _registra_kpis(lista):
    """Guarda cartões para o relatório em PDF sem desenhá-los (quando a tela mostra outra forma visual)."""
    if isinstance(st.session_state.get("_kpis_run"), list):
        st.session_state["_kpis_run"].append({"aba": st.session_state.get("_aba_atual", ""),
                                              "cartoes": [(_sem_tags(t), _sem_tags(v), _sem_tags(d), c) for t, v, d, c in lista]})


# =================================================================================== PÁGINA 2 · PROGRAMAS
_ARRASTE_JS = r"""
(function () {
  const P = window, D = document, SEL = ".st-key-__CHAVE__", TXT = ".st-key-__TXT__ input";
  if (P["__arraste___CHAVE__"]) return;
  P["__arraste___CHAVE__"] = true;
  const css = D.createElement("style");
  css.textContent = `
    ${SEL} [data-tag], ${SEL} [data-baseweb="tag"] {cursor:grab; touch-action:none; user-select:none;}
    .arraste-fantasma {position:fixed; z-index:99999; pointer-events:none; opacity:.9; transform:rotate(-2deg);
                       box-shadow:0 6px 16px rgba(0,0,0,.25); cursor:grabbing;}
    .arraste-marca {position:fixed; z-index:99998; width:3px; border-radius:2px; background:#1c5cab; pointer-events:none;}`;
  D.head.appendChild(css);
  const Q = `${SEL} [data-tag], ${SEL} [data-baseweb='tag']`;
  const tags = () => [...D.querySelectorAll(Q)];
  const rotulo = t => (t.getAttribute("aria-label") || t.textContent || "").trim();
  let ini = null, arr = null, fant = null, marca = null, destino = null;
  function onde(x, y) {
    const ts = tags(); let pos = ts.length;
    for (let i = 0; i < ts.length; i++) {
      const r = ts[i].getBoundingClientRect();
      if (y < r.top - 4) { pos = i; break; }
      if (y <= r.bottom + 4 && x < r.left + r.width / 2) { pos = i; break; }
    }
    return pos;
  }
  function mostraMarca(pos) {
    const ts = tags(); if (!ts.length) return;
    const ref = pos < ts.length ? ts[pos].getBoundingClientRect() : ts[ts.length - 1].getBoundingClientRect();
    const x = pos < ts.length ? ref.left - 4 : ref.right + 2;
    Object.assign(marca.style, {left: x + "px", top: ref.top + "px", height: ref.height + "px"});
  }
  function enviar(ordem) {
    const inp = D.querySelector(TXT); if (!inp) return;
    const set = Object.getOwnPropertyDescriptor(P.HTMLInputElement.prototype, "value").set;
    inp.focus();
    set.call(inp, JSON.stringify({o: ordem, t: Date.now()}));
    inp.dispatchEvent(new P.Event("input", {bubbles: true}));
    inp.dispatchEvent(new P.KeyboardEvent("keydown", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true}));
    inp.blur();
  }
  const ehTag = ev => ev.target.closest(Q) && !ev.target.closest("button, [role='presentation']");
  D.addEventListener("pointerdown", ev => {
    if (!ehTag(ev) || ev.button !== 0) return;
    ev.preventDefault(); ev.stopPropagation();
    const t = ev.target.closest(Q);
    ini = {x: ev.clientX, y: ev.clientY, tag: t, i: tags().indexOf(t)};
  }, true);
  D.addEventListener("mousedown", ev => { if (ehTag(ev)) { ev.preventDefault(); ev.stopPropagation(); } }, true);
  D.addEventListener("pointermove", ev => {
    if (!ini) return;
    if (!arr) {
      if (Math.hypot(ev.clientX - ini.x, ev.clientY - ini.y) < 5) return;
      arr = ini; const r = arr.tag.getBoundingClientRect();
      fant = arr.tag.cloneNode(true); fant.classList.add("arraste-fantasma");
      Object.assign(fant.style, {width: r.width + "px", height: r.height + "px", left: r.left + "px", top: r.top + "px"});
      arr.dx = ev.clientX - r.left; arr.dy = ev.clientY - r.top;
      marca = D.createElement("div"); marca.className = "arraste-marca";
      D.body.append(fant, marca); arr.tag.style.opacity = ".35";
    }
    fant.style.left = (ev.clientX - arr.dx) + "px"; fant.style.top = (ev.clientY - arr.dy) + "px";
    destino = onde(ev.clientX, ev.clientY); mostraMarca(destino);
  }, true);
  function fim() {
    if (arr) {
      const nomes = tags().map(rotulo), de = arr.i;
      let para = destino == null ? de : destino;
      arr.tag.style.opacity = ""; fant.remove(); marca.remove();
      if (para > de) para -= 1;
      if (para !== de && de >= 0) { const [m] = nomes.splice(de, 1); nomes.splice(para, 0, m); enviar(nomes); }
    }
    ini = arr = fant = marca = destino = null;
  }
  D.addEventListener("pointerup", fim, true);
  D.addEventListener("pointercancel", fim, true);
})();
"""


def ordem_do_arraste(chave, txt, opcoes, rotulo=lambda x: x):
    v = st.session_state.get(txt, "")
    if v and v != st.session_state.get(f"_{txt}_lida"):
        st.session_state[f"_{txt}_lida"] = v
        try:
            por_rot = {rotulo(o): o for o in opcoes}
            nova = [por_rot[n] for n in json.loads(v)["o"] if n in por_rot]
            if sorted(nova) == sorted(st.session_state.get(chave, [])):
                st.session_state[chave] = nova
        except (ValueError, KeyError, TypeError):
            pass


def arrastar_selecionados(chave, txt):
    """Os quadros azuis do campo de seleção podem ser arrastados para mudar a ordem (a ordem nova volta por um campo escondido)."""
    st.text_input("ordem", key=txt, label_visibility="collapsed")
    js = _ARRASTE_JS.replace("__CHAVE__", chave).replace("__TXT__", txt)
    _rodar_js(f"""<script>
    const D = window.parent.document;
    if (!window.parent["__arraste_{chave}"]) {{
      const s = D.createElement("script"); s.textContent = {json.dumps(js)}; D.head.appendChild(s);
    }}
    </script>""")


# =================================================================================== VISÃO GERAL · DESEMPENHO
PADRAO_P1 = ["BATV", "Globo Esporte", "Bahia Meio Dia"]          # programas; a faixa vem do seletor acima das abas


def _peso(prog, mes):
    return tv.n_exib(prog, mes, mes + pd.offsets.MonthEnd(0))


def _periodos(sel, met, serie_):
    meses = sorted(set(BASE.loc[BASE["programa"].isin(sel) & (BASE["metrica"] == met), "mes"]))
    meses = [pd.Timestamp(m) for m in meses]
    if serie_ == "Mês":
        return meses
    if serie_ == "Trimestre":
        q = pd.Series(1, index=pd.DatetimeIndex(meses)).groupby(pd.PeriodIndex(meses, freq="Q")).size()
        return [p.end_time.normalize().replace(day=1) for p, n in q.items() if n == 3]
    return sorted({m.year for m in meses})


def _rot_per(x, serie_):
    if serie_ == "Mês":
        return rot_mes(x)
    if serie_ == "Trimestre":
        return f"{tv.MESES[x.month - 3]}–{tv.MESES[x.month - 1]}/{str(x.year)[2:]}"
    return str(x)


def _valor_per(prog, met, x, serie_):
    """Valor do período: o mês; ou a média do trimestre/ano ponderada pelas exibições. Devolve (valor, nº de meses)."""
    s = serie(prog, met).dropna()
    if serie_ == "Mês":
        v = s.get(x, np.nan)
        return v, int(pd.notna(v))
    meses = (pd.date_range(x - pd.DateOffset(months=2), x, freq="MS") if serie_ == "Trimestre"
             else pd.date_range(f"{x}-01-01", f"{x}-12-01", freq="MS"))
    v = s.reindex(meses).dropna()
    if v.empty:
        return np.nan, 0
    w = np.array([_peso(prog, m) for m in v.index], float)
    return float((v.values * w).sum() / w.sum()), len(v)


def _dpt(a, b):
    """Diferença em pontos com seta: ▲ +0,35 pt."""
    if a is None or b is None or pd.isna(a) or pd.isna(b):
        return "<span style='color:#8a8984'>sem dado</span>"
    d = a - b
    cls, seta = ("up", "▲") if d > 0 else ("down", "▼")
    return f"<span class='{cls}'>{seta} {br(abs(d))} pt</span>"


def media_parcial(prog, met, ano, ate_mes):
    s = serie(prog, met).dropna()
    v = s[(s.index.year == ano) & (s.index.month <= ate_mes)]
    if v.empty:
        return np.nan, 0
    w = np.array([_peso(prog, m) for m in v.index], float)
    return float((v.values * w).sum() / w.sum()), len(v)


# =================================================================================== mapa de calor e curva do ano (com janela expandida)
MEDIDAS = {"v": "valor do mês", "m": "variação vs mês anterior (pt)", "a": "variação vs mesmo mês do ano anterior (pt)"}
DIVERG = ([[0, "#ff6b5e"], [.35, "#6b2f33"], [.5, "#131c31"], [.65, "#24476f"], [1, "#6aa6f0"]] if ESCURO else
          [[0, "#b42318"], [.35, "#f4b6ae"], [.5, "#f6f7fb"], [.65, "#a9c8f2"], [1, "#1c5cab"]])
CORES_ANOS = ["#aab6cf" if ESCURO else "#52514e", "#7b5cff", "#00a3a3", "#eb6834", "#c0392b", "#8a8984", "#2e7d32", "#b07d00"]


def tabela_tv(prog, met, med):
    """Ano × mês da série: valor, variação vs mês anterior ou vs mesmo mês do ano anterior (em pontos)."""
    s = serie(prog, met).dropna()
    anos = sorted(set(s.index.year), reverse=True)
    tab = pd.DataFrame([[s.get(pd.Timestamp(a, m, 1), np.nan) for m in range(1, 13)] for a in anos], index=anos, columns=MESES)
    if med == "m":
        flat = tab.sort_index().stack(future_stack=True)
        tab = (flat - flat.shift(1)).unstack().sort_index(ascending=False)
    elif med == "a":
        tab = tab - tab.shift(-1)
    tab.index.name = "Ano"
    return tab


def fig_calor_tv(tab, med, h, texto=True):
    t = tab.sort_index()
    z = t.values.astype(float)
    if med == "v":
        kw = dict(colorscale=SEQ, colorbar=dict(thickness=10, outlinewidth=0, tickfont=dict(size=10), tickformat=",.1f"),
                  hovertemplate="<b>%{y}</b> · %{x}: %{z:.2f}<extra></extra>")
        txt = [[("" if pd.isna(v) else br(v, 1)) for v in r] for r in z]
    else:
        lim = float(np.nanpercentile(np.abs(z), 95)) if np.isfinite(z).any() else 1
        kw = dict(colorscale=DIVERG, zmid=0, zmin=-lim, zmax=lim,
                  colorbar=dict(thickness=10, outlinewidth=0, tickfont=dict(size=10), tickformat="+,.1f"),
                  hovertemplate="<b>%{y}</b> · %{x}: %{z:+.2f} pt<extra></extra>")
        txt = [[("" if pd.isna(v) else sinal(v, 1)) for v in r] for r in z]
    fig = go.Figure(go.Heatmap(z=z, x=list(t.columns), y=[str(a) for a in t.index], xgap=2, ygap=2,
                               text=txt if texto else None, texttemplate="%{text}" if texto else None, textfont=dict(size=9), **kw))
    layout(fig, h).update_yaxes(autorange="reversed", tickformat="", dtick=1, tickfont=dict(size=10))
    fig.update_xaxes(tickangle=0, tickfont=dict(size=10))
    return fig


def fig_curva_tv(prog, met, anos, banda, h):
    s = serie(prog, met)
    ano_atual = int(s.dropna().index.year.max())
    fig = go.Figure()
    if banda:
        ant = [a for a in sorted(set(s.dropna().index.year)) if a < ano_atual and a not in anos]
        if ant:
            tab = pd.DataFrame({a: [s.get(pd.Timestamp(a, m, 1), np.nan) for m in range(1, 13)] for a in ant}, index=MESES)
            fig.add_scatter(x=MESES, y=tab.max(axis=1), mode="lines", line=dict(width=0), hoverinfo="skip", showlegend=False)
            fig.add_scatter(x=MESES, y=tab.min(axis=1), mode="lines", line=dict(width=0), fill="tonexty",
                            fillcolor="rgba(138,137,132,.16)", name=f"mín–máx dos outros anos ({ant[0]}–{ant[-1]})", hoverinfo="skip")
    outros = sorted([a for a in anos if a != ano_atual], reverse=True)
    for k, a in enumerate(outros + ([ano_atual] if ano_atual in anos else [])):
        cor = COR_PROG.get(prog, AZUL) if a == ano_atual else CORES_ANOS[k % len(CORES_ANOS)]
        est = dict(color=cor, width=2.6) if a == ano_atual else dict(color=cor, width=1.8, dash="dash" if k == 0 else "dot")
        y = [s.get(pd.Timestamp(a, m, 1), np.nan) for m in range(1, 13)]
        fig.add_scatter(x=MESES, y=y, mode="lines+markers", name=str(a), line=est,
                        marker=dict(size=7 if a == ano_atual else 5, color=cor, line=dict(color=CARTAO, width=1.5)),
                        hovertemplate=f"<b>{a}</b> · %{{x}}: %{{y:.2f}}<extra></extra>")
    layout(fig, h, legenda=True)
    return fig, s, ano_atual


def _guarda(dest, origem):
    st.session_state[dest] = st.session_state[origem]


def _dialogo(titulo):
    import inspect
    kw = {"width": "large"}
    if "on_dismiss" in inspect.signature(st.dialog).parameters:
        kw["on_dismiss"] = "rerun"
    return st.dialog(titulo, **kw)


def _estado_foco(foco, met, progs):
    ss = st.session_state
    if ss.get("_foco_ult") != (foco, met):          # trocar o programa em foco (ou a métrica) leva os dois quadros junto
        ss["_foco_ult"] = (foco, met)
        ss["hm_prog"] = ss["cv_prog"] = foco
        ss["hm_met"] = ss["cv_met"] = met
        ss.pop("cv_anos", None)
    ss.setdefault("hm_med", "v")
    ss.setdefault("cv_banda", True)
    for k in ("hm_prog", "cv_prog"):
        if ss.get(k) not in progs:
            ss[k] = foco


@_dialogo("Mapa de calor · detalhes")
def janela_calor():
    ss = st.session_state
    progs = [p for p in tv.PROGRAMAS if p in set(BASE["programa"])]
    c = st.columns(3)
    c[0].selectbox("Faixa ou programa", progs, index=progs.index(ss["hm_prog"]), format_func=nome_p, key="hm_prog_w",
                   on_change=_guarda, args=("hm_prog", "hm_prog_w"))
    c[1].selectbox("Métrica", tv.METRICAS, index=tv.METRICAS.index(ss["hm_met"]), format_func=lambda m: f"{m} ({tv.SIGLA[m]})",
                   key="hm_met_w", on_change=_guarda, args=("hm_met", "hm_met_w"))
    c[2].selectbox("Mostrar", list(MEDIDAS), index=list(MEDIDAS).index(ss["hm_med"]), format_func=MEDIDAS.get, key="hm_med_w",
                   on_change=_guarda, args=("hm_med", "hm_med_w"))
    prog, met, med = ss["hm_prog"], ss["hm_met"], ss["hm_med"]
    tab = tabela_tv(prog, met, med)
    s = serie(prog, met).dropna()
    if len(s):
        ult = s.index.max()
        m1, n1 = media_parcial(prog, met, ult.year, ult.month)
        m0, _ = media_parcial(prog, met, ult.year - 1, ult.month)
        st.markdown(f"""<div class="mini">
            <div>Maior mês da série<b>{br(s.max())}</b>{rot_mes(s.idxmax())}</div>
            <div>Menor mês da série<b>{br(s.min())}</b>{rot_mes(s.idxmin())}</div>
            <div>Média parcial de {ult.year} ({n1} meses)<b>{br(m1)}</b>{sinal(m1 - m0) + ' pt vs mesmo período de ' + str(ult.year - 1) if pd.notna(m0) else ''}</div>
            <div>Meses na série<b>{len(s)}</b>desde {rot_mes(s.index.min())}</div></div>""", unsafe_allow_html=True)
    if med == "v":                          # média do ano (ponderada pelas exibições) ao lado dos meses
        ma = tv.media_anual(serie(prog, met), prog)
        tab = tab.assign(ano=[ma["media"].get(a, np.nan) for a in tab.index])
    st.plotly_chart(fig_calor_tv(tab, med, 32 * len(tab) + 70), config=CFG, key="dlg_calor")
    out = BASE.copy()
    out["mes"] = out["mes"].dt.strftime("%Y-%m")
    b = st.columns([1.2, 1.4, 1])
    b[0].download_button("⬇️ Exportar tabela (CSV)", tab.to_csv(sep=";", decimal=",").encode("utf-8-sig"),
                         file_name=f"tv_{prog}_{met}.csv".replace(" ", "_"), mime="text/csv", key="dlg_dl_tab")
    b[1].download_button("⬇️ Exportar base mensal (CSV)", out.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                         file_name="tv_mensal.csv", mime="text/csv", key="dlg_dl_base")
    if b[2].button("Minimizar", icon=":material/close_fullscreen:", key="min_calor", type="primary"):
        st.rerun()


@_dialogo("Curva do ano · detalhes")
def janela_curva():
    ss = st.session_state
    progs = [p for p in tv.PROGRAMAS if p in set(BASE["programa"])]
    c = st.columns([1.3, 1, 2.2, 1.2])
    c[0].selectbox("Faixa ou programa", progs, index=progs.index(ss["cv_prog"]), format_func=nome_p, key="cv_prog_w",
                   on_change=_guarda, args=("cv_prog", "cv_prog_w"))
    c[1].selectbox("Métrica", tv.METRICAS, index=tv.METRICAS.index(ss["cv_met"]), key="cv_met_w",
                   on_change=_guarda, args=("cv_met", "cv_met_w"))
    s = serie(ss["cv_prog"], ss["cv_met"]).dropna()
    anos_disp = sorted(set(s.index.year), reverse=True)
    atual = anos_disp[0]
    padrao = [a for a in ss.get("cv_anos", [atual, atual - 1]) if a in anos_disp] or [atual]
    c[2].multiselect("Anos", anos_disp, default=padrao, key="cv_anos_w", on_change=_guarda, args=("cv_anos", "cv_anos_w"))
    c[3].toggle("Faixa dos outros anos", value=ss["cv_banda"], key="cv_banda_w", on_change=_guarda, args=("cv_banda", "cv_banda_w"))
    anos = ss.get("cv_anos", padrao) or padrao
    fig, s, ano_atual = fig_curva_tv(ss["cv_prog"], ss["cv_met"], anos, ss["cv_banda"], 430)
    st.plotly_chart(fig, config=CFG, key="dlg_curva")
    piv = pd.DataFrame([[s.get(pd.Timestamp(a, m, 1), np.nan) for m in range(1, 13)] for a in sorted(anos, reverse=True)],
                       index=sorted(anos, reverse=True), columns=MESES)
    cur = piv.loc[ano_atual].dropna() if ano_atual in piv.index else pd.Series(dtype=float)
    mini = ""
    if len(cur):
        mini += (f"<div>Melhor mês de {ano_atual}<b>{br(cur.max())}</b>{cur.idxmax()}</div>"
                 f"<div>Pior mês de {ano_atual}<b>{br(cur.min())}</b>{cur.idxmin()}</div>")
        for a in [x for x in piv.index if x != ano_atual][:2]:
            ant = piv.loc[a, cur.index].mean()
            if pd.notna(ant):
                mini += (f"<div>{ano_atual} vs {a} (mesmos meses)<b>{sinal(cur.mean() - ant)} pt</b>"
                         f"{br(cur.mean())} vs {br(ant)}</div>")
    st.markdown(f'<div class="mini">{mini}</div>', unsafe_allow_html=True)
    t = piv.copy()
    t["média"] = piv.mean(axis=1)
    t.index.name = "Ano"
    with st.expander("Tabela com os valores", expanded=False):
        st.dataframe(t.map(lambda v: "" if pd.isna(v) else br(v)), width="stretch")
    if st.button("Minimizar", icon=":material/close_fullscreen:", key="min_curva", type="primary"):
        st.rerun()


def _dupla(a, b, larg=(1, 1)):
    """Duas posições lado a lado; se só uma das duas for mostrada, ela ocupa a linha toda."""
    if a and b:
        c = st.columns(list(larg))
        return c[0], c[1]
    return st.container(), st.container()


def _meses_do_periodo(serie_, periodos):
    if serie_ == "Mês":
        return list(periodos)
    if serie_ == "Trimestre":
        return sorted({m for x in periodos for m in pd.date_range(x - pd.DateOffset(months=2), x, freq="MS")})
    return sorted({m for a in periodos for m in pd.date_range(f"{a}-01-01", f"{a}-12-01", freq="MS")})


def extras_tv(sel, met, serie_, periodos, p0, p1, foco, progs):
    """Visualizações extras escolhidas no rodapé (🧩), duas por linha."""
    pedidas = [c for c in VIS_EXTRA if mostra(c)]
    if not pedidas:
        return
    secao(4, "Mais visualizações", "escolhidas em 🧩 Visualizações da tela inicial, no rodapé")
    rot = [_rot_per(x, serie_) for x in periodos]
    faixa_txt = f"{rot[0]} a {rot[-1]}" if rot else ""
    un = {"Mês": "mês", "Trimestre": "trimestre", "Ano": "ano"}[serie_]
    rotx = lambda fig: fig.update_xaxes(tickangle=-45 if len(rot) > 8 else 0, tickfont=dict(size=10))   # noqa: E731

    def outra():
        m2 = "Share" if met == "Audiência" else "Audiência"
        with cartao(f"{m2} ({tv.SIGLA[m2]}) · mesmo período", faixa_txt):
            fig = go.Figure()
            for p in sel:
                v = [_valor_per(p, m2, x, serie_)[0] for x in periodos]
                fig.add_scatter(x=rot, y=v, name=nome_p(p), mode="lines+markers", line=dict(color=COR_PROG.get(p, CINZA), width=2.4),
                                marker=dict(size=6), hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: %{{y:.2f}}<extra></extra>")
            layout(fig, 300, legenda=True)
            rotx(fig)
            st.plotly_chart(fig, config=CFG, key="v_x_outra")

    def variacao(chave, titulo, desloc):
        with cartao(titulo, f"{tv.SIGLA[met]} · diferença em pontos · {faixa_txt}"):
            fig = go.Figure()
            for p in sel:
                v = []
                for x in periodos:
                    a = _valor_per(p, met, x, serie_)[0]
                    b = _valor_per(p, met, desloc(x), serie_)[0]
                    v.append(a - b if pd.notna(a) and pd.notna(b) else np.nan)
                fig.add_bar(x=rot, y=v, name=nome_p(p), marker_color=COR_PROG.get(p, CINZA),
                            hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: %{{y:+.2f}} pt<extra></extra>")
            layout(fig, 300, legenda=True).update_layout(barmode="group")
            fig.update_yaxes(zeroline=True, zerolinecolor=EIXO, tickformat="+,.1f")
            rotx(fig)
            st.plotly_chart(fig, config=CFG, key=chave)

    def yoy():
        variacao("v_x_yoy", f"Variação vs mesmo {un} do ano anterior",
                 (lambda x: x - 1) if serie_ == "Ano" else (lambda x: x - pd.DateOffset(years=1)))

    def mm():
        variacao("v_x_mm", f"Variação vs {un} anterior", (lambda x: x - 1) if serie_ == "Ano" else
                 (lambda x: x - pd.DateOffset(months=1 if serie_ == "Mês" else 3)))

    def tendencia():
        meses = _meses_do_periodo(serie_, periodos)
        if len(meses) < 13:
            meses = list(pd.date_range(meses[-1] - pd.DateOffset(months=35), meses[-1], freq="MS")) if meses else meses
        with cartao(f"Tendência · média móvel de 12 meses", f"{tv.SIGLA[met]} · {rot_mes(meses[0])} a {rot_mes(meses[-1])}"):
            fig = go.Figure()
            for p in sel:
                s_ = serie(p, met)
                mm12 = s_.rolling(12, min_periods=12).mean().reindex(meses)
                fig.add_scatter(x=[rot_mes(m) for m in meses], y=s_.reindex(meses).values, name=nome_p(p) + " (mês)", mode="lines",
                                line=dict(color=COR_PROG.get(p, CINZA), width=1, dash="dot"), opacity=.5, showlegend=False,
                                hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: %{{y:.2f}}<extra></extra>")
                fig.add_scatter(x=[rot_mes(m) for m in meses], y=mm12.values, name=nome_p(p), mode="lines",
                                line=dict(color=COR_PROG.get(p, CINZA), width=2.8),
                                hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}<br>média de 12 meses: %{{y:.2f}}<extra></extra>")
            layout(fig, 300, legenda=True)
            fig.update_xaxes(tickangle=-45, tickfont=dict(size=10), nticks=14)
            st.plotly_chart(fig, config=CFG, key="v_x_tendencia")

    def indice():
        alvo = [p for p in sel if p != tv.FAIXA]
        with cartao(f"Índice vs TV Bahia (6h às 24h)", f"{tv.SIGLA[met]} do programa ÷ {tv.SIGLA[met]} da faixa × 100 · {faixa_txt}"):
            if not alvo:
                st.markdown('<div class="vs">Escolha ao menos um programa (além da faixa) no topo.</div>', unsafe_allow_html=True)
                return
            fig = go.Figure()
            for p in alvo:
                v = []
                for x in periodos:
                    a, b = _valor_per(p, met, x, serie_)[0], _valor_per(tv.FAIXA, met, x, serie_)[0]
                    v.append(a / b * 100 if pd.notna(a) and pd.notna(b) and b else np.nan)
                fig.add_scatter(x=rot, y=v, name=nome_p(p), mode="lines+markers", line=dict(color=COR_PROG.get(p, CINZA), width=2.4),
                                hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: índice %{{y:.0f}}<extra></extra>")
            fig.add_hline(y=100, line=dict(color=CINZA, dash="dot", width=1))
            layout(fig, 300, legenda=True)
            fig.update_yaxes(tickformat=",.0f")
            rotx(fig)
            st.plotly_chart(fig, config=CFG, key="v_x_indice")

    def ranking():
        ult = BASE["mes"].max()
        vals = sorted([(p, serie(p, met).get(ult, np.nan)) for p in progs if pd.notna(serie(p, met).get(ult, np.nan))],
                      key=lambda t: t[1])
        with cartao(f"Ranking dos programas · {rot_mes(ult)}", f"{tv.SIGLA[met]} · selecionados em cor"):
            fig = go.Figure(go.Bar(y=[nome_p(p) for p, _ in vals], x=[v for _, v in vals], orientation="h",
                                   marker_color=[COR_PROG.get(p, CINZA) if p in sel else CINZA_CLARO for p, _ in vals],
                                   text=[br(v) for _, v in vals], textposition="outside", cliponaxis=False,
                                   hovertemplate="<b>%{y}</b>: %{x:.2f}<extra></extra>"))
            layout(fig, 320)
            fig.update_xaxes(showgrid=True, gridcolor=GRADE)
            st.plotly_chart(fig, config=CFG, key="v_x_ranking")

    def sazonal():
        s_ = serie(foco, met).dropna()
        ano_f = int(s_.index.year.max())
        with cartao(f"Sazonalidade por mês · {nome_p(foco)}",
                    f"{tv.SIGLA[met]} de cada mês de {s_.index.year.min()} a {ano_f} · ◆ = {ano_f}"):
            fig = go.Figure()
            fig.add_box(x=[MESES[m - 1] for m in s_.index.month], y=s_.values, marker_color=COR_PROG.get(foco, AZUL),
                        boxmean=True, showlegend=False, name=nome_p(foco), hovertemplate="%{x}: %{y:.2f}<extra></extra>")
            at = s_[s_.index.year == ano_f]
            fig.add_scatter(x=[MESES[m - 1] for m in at.index.month], y=at.values, mode="markers", name=str(ano_f),
                            marker=dict(symbol="diamond", size=10, color=TINTA, line=dict(color=CARTAO, width=1)),
                            hovertemplate=f"{ano_f} · %{{x}}: %{{y:.2f}}<extra></extra>")
            layout(fig, 300, legenda=True)
            fig.update_xaxes(categoryorder="array", categoryarray=MESES)
            st.plotly_chart(fig, config=CFG, key="v_x_sazonal")

    funcs = {"outra": outra, "yoy": yoy, "mm": mm, "tendencia": tendencia, "indice": indice, "ranking": ranking,
             "sazonal": sazonal}
    for k in range(0, len(pedidas), 2):
        par = pedidas[k:k + 2]
        cols = st.columns(2) if len(par) == 2 else [st.container()]
        for col, cod in zip(cols, par):
            with col:
                funcs[cod]()


def _icone_resumo(f_):
    t = _sem_tags(f_).lower()
    if "maior alta" in t:
        return "⇅", "neutro"
    if "lidera" in t:
        return "★", "sobe"
    alta, queda = t.count("alta de") + t.count("acima"), t.count("queda de") + t.count("abaixo")
    return ("▲", "sobe") if alta > queda else (("▼", "desce") if queda > alta else ("●", "neutro"))


def resumo_tv(sel, met, ult, progs):
    """Frases curtas com os números do último mês (como o resumo do painel de rádio)."""
    un = "pt" if met == "Audiência" else "p.p."
    suf = "" if met == "Audiência" else "%"
    m_ant, m_aa = ult - pd.DateOffset(months=1), ult - pd.DateOffset(years=1)

    def var(d, rot):
        if d is None or pd.isna(d):
            return None
        if abs(d) < .005:
            return f"estável vs {rot}"
        return f"{'alta' if d > 0 else 'queda'} de {br(abs(d))} {un} vs {rot}"

    frases = []
    for p in sel[:4]:
        s = serie(p, met)
        v = s.get(ult, np.nan)
        if pd.isna(v):
            continue
        partes = [x for x in (var(v - s.get(m_ant, np.nan), rot_mes(m_ant)), var(v - s.get(m_aa, np.nan), rot_mes(m_aa))) if x]
        frases.append(f"<b>{nome_p(p)}</b> marcou <b>{br(v)}{suf}</b> de {met.lower()} em {rot_mes(ult)}"
                      + (": " + " e ".join(partes) if partes else "") + ".")
    faixa = sel[0] if sel else None
    if faixa in diario.FAIXAS:
        m1, _ = media_parcial(faixa, met, ult.year, ult.month)
        m0, _ = media_parcial(faixa, met, ult.year - 1, ult.month)
        if pd.notna(m1) and pd.notna(m0):
            d = m1 - m0
            periodo = f"jan–{tv.MESES[ult.month - 1]}" if ult.month < 12 else "o ano"
            frases.append(f"Na média de {ult.year} ({periodo}), {nome_p(faixa)} tem <b>{br(m1)}{suf}</b>, "
                          + (f"{br(abs(d))} {un} {'acima' if d > 0 else 'abaixo'} do mesmo período de {ult.year - 1}."
                             if abs(d) >= .005 else f"igual ao mesmo período de {ult.year - 1}."))
    vari = []
    for p in progs:
        s = serie(p, met)
        if pd.notna(s.get(ult, np.nan)) and pd.notna(s.get(m_aa, np.nan)):
            vari.append((p, s[ult] - s[m_aa]))
    if len(vari) >= 2:
        vari.sort(key=lambda x: x[1])
        (pq, dq), (pa, da) = vari[0], vari[-1]
        if da > 0 and dq < 0:
            frases.append(f"Entre os programas, a maior alta vs {rot_mes(m_aa)} foi do <b>{nome_p(pa)}</b> ({sinal(da)} {un}); "
                          f"a maior queda, do <b>{nome_p(pq)}</b> ({sinal(dq)} {un}).")
    return frases


_PH_ALERTAS = None


def lista_alertas():
    """Alertas do momento (audiência, metas, concorrência e futebol), recalculados a cada abertura."""
    if alertas is None:
        return []
    # os alertas só mudam quando os dados mudam: o resultado fica guardado na sessão (cada clique não recalcula)
    chave = (BASE.shape, str(BASE["mes"].max()) if len(BASE) else "", CONC.shape, str(CONC["mes"].max()) if len(CONC) else "",
             FUT.shape, str(ATIVA))
    guardado = st.session_state.get("_alertas_cache")
    if guardado and guardado[0] == chave:
        return guardado[1]
    try:
        jogos = futebol.jogos(FUT, "Audiência") if len(FUT) else None
        lst = alertas.todos(BASE, R.get("vs") if R else None, CONC, jogos, nomes={p: nome_p(p) for p in tv.PROGRAMAS})
        st.session_state["_alertas_cache"] = (chave, lst)
        return lst
    except Exception as ex:                       # não esconde o problema: o cartão mostra que não conseguiu calcular
        return [{"tipo": "erro", "nivel": "alto", "sinal": "muda", "peso": 0,
                 "texto": f"Não consegui calcular os alertas ({html_esc(ex.__class__.__name__)}: {html_esc(str(ex)[:120])})."}]


def _cartao_alertas():
    if not mostra("alertas"):
        return
    lst = lista_alertas()
    ic = {"alta": ("▲", "sobe"), "queda": ("▼", "desce"), "muda": ("●", "neutro")}
    def li(a):
        i, c = ic.get(a["sinal"], ("●", "neutro"))
        tag = alertas.TIPOS.get(a["tipo"], "Aviso")
        forte = ' style="font-weight:600"' if a["nivel"] == "alto" else ""
        cor_tag = {"Audiência": "#2a78d6", "Metas": "#7b5cff", "Concorrência": "#eb6834", "Futebol": "#1baf7a"}.get(tag, "#8a8984")
        return (f'<li><span class="ic {c}">{i}</span><span{forte}><span style="display:inline-block; margin-right:7px; padding:0 8px; '
                f'border-radius:999px; font-size:.68rem; font-weight:700; text-transform:uppercase; letter-spacing:.04em; '
                f'color:{cor_tag}; background:color-mix(in srgb, {cor_tag} 14%, transparent)">{tag}</span>{a["texto"]}</span></li>')
    with cartao("🔔 Alertas · o que saiu do padrão", "audiência, metas, concorrência e futebol nos dados mais recentes"
                + (f" · {len(lst)} no total" if lst else "")):
        if not lst:
            st.markdown('<div class="vs">Nada fora do padrão nos dados mais recentes.</div>', unsafe_allow_html=True)
            return
        resto = "".join(li(a) for a in lst[3:])
        st.markdown('<ul class="resumo">' + "".join(li(a) for a in lst[:3]) + "</ul>"
                    + (f'<details style="margin-top:6px"><summary class="vs" style="cursor:pointer">ver os outros {len(lst) - 3} alertas</summary>'
                       f'<ul class="resumo">{resto}</ul></details>' if resto else ""), unsafe_allow_html=True)


def pagina_desempenho():
    if BASE.empty:
        st.warning("A base mensal está vazia: falta o arquivo dados/tv_mensal.csv no repositório.")
        return
    # a faixa (6h ou 7h às 24h) é escolhida só no seletor acima das abas e entra sempre nos gráficos; aqui, só os programas
    faixa = faixa_atual()
    progs = [p for p in tv.PROGRAMAS if p in set(BASE["programa"]) and p not in diario.FAIXAS]
    f = st.columns([3.6, 1.2, 1.0, 2.2])
    ordem_do_arraste("p1_progs", "p1_ordem_txt", progs, nome_p)
    if "p1_progs" not in st.session_state:
        st.session_state["p1_progs"] = [p for p in PADRAO_P1 if p in progs]
    elif any(p not in progs for p in st.session_state["p1_progs"]):
        st.session_state["p1_progs"] = [p for p in st.session_state["p1_progs"] if p in progs]
    with f[0]:
        sel_progs = st.multiselect("Programas", progs, key="p1_progs", format_func=nome_p, placeholder="Escolha os programas",
                                   help=f"A faixa ({nome_p(faixa)}) vem do seletor \"Faixa horária de referência\", acima das abas, "
                                        "e aparece sempre nos gráficos. Arraste os quadros para mudar a ordem dos programas.")
        arrastar_selecionados("p1_progs", "p1_ordem_txt")
    sel = ([faixa] if faixa in set(BASE["programa"]) else []) + list(sel_progs)
    met = f[1].selectbox("Métrica", tv.METRICAS, key="p1_met", format_func=lambda m: f"{m} ({tv.SIGLA[m]})")
    serie_ = f[2].selectbox("Série", ["Mês", "Trimestre", "Ano"], key="p1_serie",
                            help="Trimestre e ano = média dos meses ponderada pelo número de exibições (como o acumulado oficial).")
    pers = _periodos(sel, met, serie_)
    if not pers:
        st.warning("Sem dados para a seleção.")
        return
    n_pad = {"Mês": 13, "Trimestre": 8, "Ano": len(pers)}[serie_]
    p0, p1 = f[3].select_slider("Período", options=pers, value=(pers[max(0, len(pers) - n_pad)], pers[-1]),
                                format_func=lambda x: _rot_per(x, serie_), key=f"p1_per_{serie_}")
    periodos = [x for x in pers if p0 <= x <= p1]
    st.session_state["_filtros_txt"] = (f"Faixa: {nome_p(faixa)} · Programas: {', '.join(nome_p(p) for p in sel_progs) or 'nenhum'} · "
                                        f"Métrica: {met.lower()} · "
                                        f"Série: {serie_.lower()} · Período: {_rot_per(p0, serie_)} a {_rot_per(p1, serie_)}")

    # ---- KPIs: último mês e média do ano (parcial) de cada programa selecionado
    ult = BASE["mes"].max()
    ano = ult.year
    global _PH_ALERTAS
    _PH_ALERTAS = st.container()             # o cartão de alertas é preenchido no fim (precisa da concorrência e do futebol)
    secao(1, "Indicadores do último mês", f"{rot_mes(ult)} · {nome_p(faixa)}" + (" e programas selecionados" if sel_progs else ""))
    lista = []
    for p in sel:
        s = serie(p, met)
        v = s.get(ult, np.nan)
        ant, aa = s.get(ult - pd.DateOffset(months=1), np.nan), s.get(ult - pd.DateOffset(years=1), np.nan)
        cor = COR_PROG.get(p, CINZA)
        m1, n1 = media_parcial(p, met, ano, ult.month)
        m0, _ = media_parcial(p, met, ano - 1, ult.month)
        parcial = ult.month < 12
        # um cartão por programa: o mês e a média do ano juntos (antes eram dois cartões)
        lista.append((f"{nome_p(p)} · {rot_mes(ult)}", br(v),
                      f"{_dpt(v, ant)} vs mês anterior ({rot_mes(ult - pd.DateOffset(months=1))})<br>"
                      f"{_dpt(v, aa)} vs mesmo mês do ano anterior ({rot_mes(ult - pd.DateOffset(years=1))})<br>"
                      f"<b>Média {ano}" + (f" (jan–{tv.MESES[ult.month - 1]})" if parcial else "") + f": {br(m1)}</b> · "
                      f"{_dpt(m1, m0)} vs {ano - 1}", cor,
                      s[(s.index > ult - pd.DateOffset(months=13)) & (s.index <= ult)].tolist()))
    kpis(lista)
    frases = resumo_tv(sel, met, ult, progs)
    st.session_state["_resumo_run"] = [_sem_tags(f_) for f_ in frases]
    if mostra("resumo") and frases:
        with cartao("Resumo", f"gerado a partir dos números de {rot_mes(ult)} · {met.lower()}"):
            st.markdown('<ul class="resumo">' + "".join(
                f'<li><span class="ic {_icone_resumo(f_)[1]}">{_icone_resumo(f_)[0]}</span><span>{f_}</span></li>' for f_ in frases)
                + "</ul>", unsafe_allow_html=True)

    if any(mostra(c) for c in ("evolucao", "desempenho", "anual")):
        secao(2, "Evolução e desempenho", "período, média do ano e posição entre os programas")
    if mostra("evolucao"):
        # ---- evolução
        nome_s = {"Mês": "mês", "Trimestre": "trimestre", "Ano": "ano"}[serie_]
        with cartao(f"Evolução por {nome_s} · {met.lower()}", f"{tv.SIGLA[met]} · {_rot_per(p0, serie_)} a {_rot_per(p1, serie_)}"):
            rot = [_rot_per(x, serie_) for x in periodos]
            fig = go.Figure()
            n_barras = len(periodos) * len(sel)
            for p in sel:
                vals = [_valor_per(p, met, x, serie_) for x in periodos]
                v = [a for a, _ in vals]
                info = [("ano incompleto: " + str(n) + " meses" if serie_ == "Ano" and 0 < n < 12 else "") for _, n in vals]
                fig.add_bar(x=rot, y=v, name=nome_p(p), marker_color=COR_PROG.get(p, CINZA),
                            text=[br(x, 1) for x in v] if n_barras <= 40 else None, textposition="outside",
                            textfont=dict(size=9), cliponaxis=False, customdata=info,
                            hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: %{{y:.2f}} %{{customdata}}<extra></extra>")
            layout(fig, 340, legenda=True).update_layout(barmode="group", bargap=.22, bargroupgap=.06)
            if len(periodos) > 8:
                fig.update_xaxes(tickangle=-45, tickfont=dict(size=10))
            st.plotly_chart(fig, config=CFG, key="v_evol")

    # ---- desempenho do último mês (todas as séries) + média anual (cada um pode ser tirado no rodapé)
    _cd, _ca = _dupla(mostra("desempenho"), mostra("anual"), (1.1, 1))
    if mostra("desempenho"):
        with _cd, cartao(f"Desempenho · {rot_mes(ult)}", f"todos os programas · selecionados em destaque"):
            m_ant, m_aa = ult - pd.DateOffset(months=1), ult - pd.DateOffset(years=1)

            def _d(a, b):
                if pd.isna(a) or pd.isna(b):
                    return "<td class='n' style='color:#8a8984'>–</td>"
                return f"<td class='n' style='color:{SOBE if a > b else DESCE}'>{sinal(a - b)}</td>"
            linhas = ""
            for p in progs:
                cel = ""
                for m in tv.METRICAS:
                    s = serie(p, m)
                    v = s.get(ult, np.nan)
                    cel += f"<td class='n'><b>{br(v)}</b></td>" + _d(v, s.get(m_ant, np.nan)) + _d(v, s.get(m_aa, np.nan))
                estilo = f" style='background:{REALCE}'" if p in sel else ""
                linhas += (f"<tr{estilo}><td><span style='color:{COR_PROG.get(p, CINZA)}'>■</span> "
                           f"{'<b>' + nome_p(p) + '</b>' if p in sel else nome_p(p)}</td>{cel}</tr>")
            st.markdown(f"<div style='overflow-x:auto'><table class='rk'><tr><th></th><th class='n'>Aud.</th>"
                        f"<th class='n'>Δ mês ant.<br>{rot_mes(m_ant)}</th><th class='n'>Δ ano ant.<br>{rot_mes(m_aa)}</th>"
                        f"<th class='n'>Share</th><th class='n'>Δ mês ant.<br>{rot_mes(m_ant)}</th><th class='n'>Δ ano ant.<br>{rot_mes(m_aa)}</th></tr>"
                        f"{linhas}</table></div>", unsafe_allow_html=True)
    if mostra("anual"):
        with _ca, cartao(f"Média anual · {met.lower()}", "média ponderada pelas exibições · barra clara = ano incompleto"):
            fig = go.Figure()
            for p in sel:
                ma = tv.media_anual(serie(p, met), p)
                ma = ma[ma.index >= 2020]
                fig.add_bar(x=[str(a) for a in ma.index], y=ma["media"], name=nome_p(p),
                            marker=dict(color=COR_PROG.get(p, CINZA), opacity=[1 if n == 12 else .5 for n in ma["meses"]]),
                            customdata=[f"{n} meses" + (" · ano incompleto" if n < 12 else "") for n in ma["meses"]],
                            hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: %{{y:.2f}} (%{{customdata}})<extra></extra>")
            layout(fig, 300, legenda=True).update_layout(barmode="group", bargap=.25, bargroupgap=.05)
            fig.update_xaxes(type="category", categoryorder="category ascending")
            st.plotly_chart(fig, config=CFG, key="v_media_anual")

    # ---- programa em foco
    if any(mostra(c) for c in ("curva", "calor", "comparativo")):
        secao(3, "Histórico e sazonalidade", "o programa em foco ao longo dos anos e o comparativo do período")
    if mostra("curva") or mostra("calor") or mostra("sazonal"):
        foco = st.segmented_control("Programa em foco nos gráficos abaixo", sel, default=sel[0], format_func=nome_p,
                                    key="p1_foco_" + "_".join(sel)) or sel[0]
    else:
        foco = sel[0]
    _estado_foco(foco, met, progs)
    ss = st.session_state
    _cc, _cm = _dupla(mostra("curva"), mostra("calor"), (1, 1))
    if mostra("curva"):
        with _cc:
            anos_c = ss.get("cv_anos") or [ano, ano - 1]
            with cartao(f"Curva do ano · {nome_p(ss['cv_prog'])}",
                        f"{ss['cv_met'].lower()} · " + " vs ".join(str(a) for a in sorted(anos_c, reverse=True))):
                if st.button("", icon=":material/open_in_full:", key="exp_curva", help="Expandir: mais anos, faixa e detalhes"):
                    janela_curva()
                fig, _, _ = fig_curva_tv(ss["cv_prog"], ss["cv_met"], anos_c, ss["cv_banda"], 300)
                st.plotly_chart(fig, config=CFG, key="v_curva")
    if mostra("calor"):
        with _cm:
            with cartao(f"Mapa de calor · {nome_p(ss['hm_prog'])}", f"{ss['hm_met'].lower()} · {MEDIDAS[ss['hm_med']]}"):
                if st.button("", icon=":material/open_in_full:", key="exp_calor", help="Expandir: filtros, valores e exportação"):
                    janela_calor()
                st.plotly_chart(fig_calor_tv(tabela_tv(ss["hm_prog"], ss["hm_met"], ss["hm_med"]), ss["hm_med"], 300),
                                config=CFG, key="v_calor")

    if mostra("comparativo"):
        # ---- comparativo em linhas
        with cartao(f"Comparativo · {met.lower()}", f"{_rot_per(p0, serie_)} a {_rot_per(p1, serie_)}"):
            rot = [_rot_per(x, serie_) for x in periodos]
            fig = go.Figure()
            un = {"Mês": "mês", "Trimestre": "trimestre", "Ano": "ano"}[serie_]
            for p in sel:
                v = np.array([_valor_per(p, met, x, serie_)[0] for x in periodos], float)
                if np.all(np.isnan(v)):
                    continue
                if serie_ == "Ano":
                    ant = [_valor_per(p, met, x - 1, serie_)[0] for x in periodos]
                    aa = [np.nan] * len(periodos)
                else:
                    passo = pd.DateOffset(months=1 if serie_ == "Mês" else 3)
                    ant = [_valor_per(p, met, x - passo, serie_)[0] for x in periodos]
                    aa = [_valor_per(p, met, x - pd.DateOffset(years=1), serie_)[0] for x in periodos]
                info = [("" if pd.isna(b) else f"<br>{sinal(a - b)} pt vs {un} anterior") +
                        ("" if pd.isna(c) else f"<br>{sinal(a - c)} pt vs mesmo {un} do ano anterior") for a, b, c in zip(v, ant, aa)]
                ok = np.where(~np.isnan(v))[0]
                ultimo = int(ok[-1])
                fig.add_scatter(x=rot, y=v, name=nome_p(p), mode="lines+markers+text", line=dict(color=COR_PROG.get(p, CINZA), width=2.5),
                                marker=dict(size=6), text=[br(x) if k == ultimo else "" for k, x in enumerate(v)],
                                textposition="middle right", textfont=dict(size=11, color=COR_PROG.get(p, CINZA)), customdata=info,
                                hovertemplate=f"<b>{nome_p(p)}</b> · %{{x}}: %{{y:.2f}}%{{customdata}}<extra></extra>")
            layout(fig, 320, legenda=True)
            fig.update_xaxes(tickangle=-45 if len(periodos) > 8 else 0, tickfont=dict(size=10), range=[-0.3, len(periodos) - 0.35])
            st.plotly_chart(fig, config=CFG, key="v_linhas")

    extras_tv(sel, met, serie_, periodos, p0, p1, foco, progs)
    st.markdown('<div class="rodape">Audiência (Rat%) e share (Shr%) · TT Domicílios · Grande Salvador · Kantar IBOPE (Instar). '
                'Δ em pontos (pt). Programas: média dos dias em que vão ao ar.</div>', unsafe_allow_html=True)


def _indice_secoes(slug):
    """Faixa de atalhos no topo da aba: um clique rola até a seção (a rolagem é feita pelo script do menu)."""
    if len(_SECOES) < 3:
        return
    chips = "".join(f'<a href="#" data-sec="sec-{slug}-{i}">{n} · {html_esc(t)}</a>' for i, (n, t) in enumerate(_SECOES, 1))
    st.markdown(f'<div class="indice"><span>Ir para</span>{chips}</div>', unsafe_allow_html=True)


def _aba_segura(nome, func, *args, indice=False):
    """Uma aba com problema mostra o erro dentro dela e não derruba o resto (as outras abas, o rodapé e o PIPECO)."""
    _SECOES.clear()
    ph_indice = st.container() if indice else None
    try:
        func(*args)
        if ph_indice is not None:
            with ph_indice:
                _indice_secoes(_slug_aba(st.session_state.get("_aba_atual", "")))
    except Exception as ex:
        if type(ex).__name__ in ("StopException", "RerunException"):            # controle do próprio Streamlit
            raise
        registra("painel.erro_aba", "falha", recurso_tipo="aba", detalhe=f"{nome}: {ex.__class__.__name__}")
        st.error(f"A aba **{nome}** teve um problema e não pôde ser exibida ({ex.__class__.__name__}: "
                 f"{str(ex).splitlines()[0][:200] if str(ex) else ''}). O restante do painel segue funcionando. "
                 f"Versão: {VERSAO_PAINEL}.")


with paginas[ABAS.index("Visão geral")], _remonta("Visão geral"):
    st.session_state["_aba_atual"] = "Visão geral"
    if _calcula("Visão geral"):
        _aba_segura("Visão geral", pagina_desempenho, indice=True)


# =================================================================================== PÁGINA 3 · RESULTADOS DETALHADOS
def _cel_p(p):
    s = tv.semaforo(p)
    return f"<td class='n' style='background:{COR_SEM_CLARO[s]}'>{tv.fmt_p(p)}</td>"


def pagina_visao():
    if not R:
        secao(2, "Metas e projeções por programa", "modelo mensal")
        st.info("Nenhuma rodada do modelo mensal dos programas. Envie a planilha resultado_projecao_*.xlsx em ⚙ Atualizar dados (no rodapé).")
        return
    F = R["fech"]
    vs = R.get("vs")
    secao(2, "Metas e projeções por programa", f"modelo mensal · rodada com dados até {CORTE:%d/%m/%Y} · comparação com a rodada de {ANT}")
    lista, cards = [], ""
    progs = F.drop(index=tv.FAIXA, level=0, errors="ignore")
    grupos = {s_: [ix for ix, p in progs["p100"].items() if tv.semaforo(p) == s_] for s_ in COR_SEM if s_ != "–"}
    rot = {"Provável": "prováveis (≥ 80%)", "Indefinido": "indefinidas (20–80%)", "Improvável": "improváveis (< 20%)"}
    for s_, ixs in grupos.items():
        lista.append((f"Programas · {rot[s_]}", str(len(ixs)), f"de {len(progs)} metas 100% (audiência e share)", COR_SEM[s_]))
    n_tot = max(1, len(progs))
    seg = "".join(f'<i style="width:{len(ixs) / n_tot * 100:.1f}%; background:{COR_SEM[s_]}"></i>' for s_, ixs in grupos.items())
    nums = "".join(f'<div><b style="color:{COR_SEM[s_]}">{len(ixs)}</b>{rot[s_]}</div>' for s_, ixs in grupos.items())
    lst = (f'<div class="lst"><span style="color:{COR_SEM["Provável"]}">Prováveis:</span> {_lista(_agrupa(grupos["Provável"]))}<br>'
           f'<span style="color:{COR_SEM["Indefinido"]}">Em aberto:</span> {_lista(_agrupa(grupos["Indefinido"]))}<br>'
           f'<span style="color:{COR_SEM["Improvável"]}">Improváveis:</span> {_lista(_agrupa(grupos["Improvável"]))}</div>')
    cards += (f'<div class="gcard resumo" style="--c:{AZUL}; display:block"><div class="gtxt"><div class="gk">Programas · '
              f'{len(progs)} metas 100% (audiência e share)</div><div class="seg">{seg}</div><div class="gnum">{nums}</div>{lst}'
              f'</div></div>')
    _registra_kpis(lista)
    st.markdown(f'<div class="hero">{cards}</div>', unsafe_allow_html=True)

    # ---- painel da meta 100%
    with cartao("Painel da meta 100%", f"chance de fechar {ANO} na meta 100% · barra = fechamento projetado em % da meta · "
                                       f"variação vs rodada de {ANT}"):
        blocos = ""
        for prog in [p for p in tv.PROGRAMAS if p in F.index.get_level_values(0)]:
            cel = ""
            for met in tv.METRICAS:
                if (prog, met) not in F.index:
                    continue
                p = F.loc[(prog, met), "p100"]
                s = tv.semaforo(p)
                d = dpp(vs.loc[(prog, met), "dp"]) if vs is not None and (prog, met) in vs.index else ""
                pm = F.loc[(prog, met), "fech"] / F.loc[(prog, met), "meta100"] * 100
                cel += (f'<div class="c" style="background:{COR_SEM[s]}" title="fecha em {br(F.loc[(prog, met), "fech"])} · '
                        f'meta {br(F.loc[(prog, met), "meta100"])}"><div class="m">{met}</div>'
                        f'<div class="p">{tv.fmt_p(p)}</div><div class="bar"><i style="width:{min(pm, 115) / 1.15:.0f}%"></i></div>'
                        f'<div class="x">{br(pm, 1)}% da meta{" · " + d if d else ""}</div></div>')
            blocos += f'<div class="pg"><div class="n">{nome_p(prog)} <span>· {tv.DIAS_TXT.get(prog, "")}</span></div><div class="par">{cel}</div></div>'
        st.markdown(f'<div class="painel">{blocos}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="rodape">Verde ≥ 80% · amarelo 20–80% · vermelho &lt; 20%</div>', unsafe_allow_html=True)

    c1, c2 = st.columns(2)
    with c1, cartao("Fechamento projetado em % da meta 100%", "acima de 100% = meta atingida no cenário central"):
        fig = go.Figure()
        ordem = [p for p in tv.PROGRAMAS if p in F.index.get_level_values(0)][::-1]
        for i, met in enumerate(tv.METRICAS):
            v = [F.loc[(p, met), "fech"] / F.loc[(p, met), "meta100"] * 100 if (p, met) in F.index else np.nan for p in ordem]
            sem = [tv.semaforo(F.loc[(p, met), "p100"]) if (p, met) in F.index else "–" for p in ordem]
            fig.add_bar(y=ordem, x=v, orientation="h", name=met, xaxis=f"x{i + 1 if i else ''}",
                        marker_color=[COR_SEM[s] for s in sem], text=[f"{br(x, 1)}%" for x in v], textposition="outside",
                        textfont=dict(size=10), cliponaxis=False,
                        customdata=[[tv.fmt_p(F.loc[(p, met), 'p100']), br(F.loc[(p, met), 'fech']), br(F.loc[(p, met), 'meta100'])]
                                    if (p, met) in F.index else ["", "", ""] for p in ordem],
                        hovertemplate="<b>%{y} · " + met + "</b><br>fechamento %{customdata[1]} · meta %{customdata[2]}"
                                      "<br>%{x:.1f}% da meta · chance %{customdata[0]}<extra></extra>")
        lo = min(90, np.nanmin([F["fech"] / F["meta100"] * 100]) - 2)
        layout(fig, 400).update_layout(
            xaxis=dict(domain=[0, .47], range=[lo, 115], ticksuffix="%", title_text="Audiência", title_font=dict(size=11)),
            xaxis2=dict(domain=[.53, 1], range=[lo, 115], ticksuffix="%", title_text="Share", title_font=dict(size=11),
                        showgrid=False, linecolor=EIXO, tickfont=dict(size=11)),
            bargap=.35)
        for ax in ("x", "x2"):
            fig.add_shape(type="line", xref=ax, yref="paper", x0=100, x1=100, y0=0, y1=1, line=dict(color=TINTA, width=1, dash="dot"))
        fig.update_yaxes(tickfont=dict(size=11))
        fig.update_xaxes(tickformat=".0f", gridcolor=GRADE, showgrid=True)
        st.plotly_chart(fig, config=CFG, key="v_pct_meta")

    with c2, cartao(f"O que mudou desde {ANT}", "chance da meta 100% · rodada anterior → agora"):
        if vs is None:
            st.info("A planilha desta rodada não traz a comparação com a rodada anterior.")
        else:
            v = vs.reindex([(p, m) for p in tv.PROGRAMAS for m in tv.METRICAS if (p, m) in vs.index])[::-1]
            rot_y = [f"{p} · {'aud.' if m == 'Audiência' else 'share'}" for p, m in v.index]
            fig = go.Figure()
            for x0, x1, cor in [(0, 20, "rgba(198,40,40,.07)"), (20, 80, "rgba(245,166,35,.09)"), (80, 100, "rgba(46,125,50,.08)")]:
                fig.add_vrect(x0=x0, x1=x1, fillcolor=cor, line_width=0, layer="below")
            for y, a, b in zip(rot_y, v["p_ant"] * 100, v["p"] * 100):
                fig.add_scatter(x=[a, b], y=[y, y], mode="lines", line=dict(color=CINZA_CLARO, width=2), hoverinfo="skip", showlegend=False)
            fig.add_scatter(x=v["p_ant"] * 100, y=rot_y, mode="markers", name=f"rodada de {ANT}",
                            marker=dict(size=8, color=CARTAO, line=dict(color=CINZA, width=1.5)),
                            hovertemplate="%{y}<br>" + ANT + ": %{x:.1f}%<extra></extra>")
            fig.add_scatter(x=v["p"] * 100, y=rot_y, mode="markers", name="agora",
                            marker=dict(size=10, color=[COR_SEM[tv.semaforo(p)] for p in v["p"]],
                                        symbol=["star" if str(m).upper().startswith("MUDOU") else "circle" for m in v.get("mudou", [""] * len(v))]),
                            customdata=[dpp(x) for x in v["dp"]],
                            hovertemplate="%{y}<br>agora: %{x:.1f}% (%{customdata})<extra></extra>")
            layout(fig, 400, legenda=True).update_xaxes(range=[-2, 102], ticksuffix="%", showgrid=True, gridcolor=GRADE,
                                                         tickvals=[0, 20, 50, 80, 100])
            fig.update_yaxes(tickfont=dict(size=10))
            st.plotly_chart(fig, config=CFG, key="v_mudou")
            mud = [f"{p} ({'aud.' if m == 'Audiência' else 'share'})" for (p, m), x in vs["mudou"].items()
                   if str(x).upper().startswith("MUDOU")] if "mudou" in vs else []
            if mud:
                st.markdown(f'<div class="rodape">★ trocou de cor: {_lista(mud)}</div>', unsafe_allow_html=True)
    st.markdown(f'<div class="rodape">Fonte: Kantar IBOPE (Instar) · TT Domicílios · Grande Salvador · metas do BI. '
                f'Chance = parcela dos cenários simulados (Monte Carlo) em que o fechamento do ano fica na meta ou acima.</div>',
                unsafe_allow_html=True)


def _exib(prog, met):
    """(exibições até o corte, exibições em cada mês restante) — da planilha da rodada ou pelo calendário."""
    meses = list(mensal_proj(prog, met).index)
    try:
        a = R["acum"].loc[(prog, met)]
        n = float(a[next(c for c in a.index if str(c).startswith("exib. até"))])
        w = [float(x) for x in str(a[next(c for c in a.index if str(c).startswith("exib.") and "/" in str(c) and "até" not in str(c))]).split("/")]
        if len(w) == len(meses):
            return n, np.array(w)
    except (KeyError, StopIteration, ValueError, TypeError):
        pass
    n = tv.n_exib(prog, pd.Timestamp(ANO, 1, 1), CORTE)
    return float(n), np.array([tv.n_exib(prog, m, m + pd.offsets.MonthEnd(0)) for m in meses], float)


def _nivel(v, r):
    for m, rot in [("meta120", "Meta 120%"), ("meta100", "Meta 100%"), ("meta75", "Meta 75%")]:
        if v >= r[m] - 1e-9:
            return rot
    return "abaixo da 75%"


def grafico_ano(prog, met, chave):
    r = linha(prog, met)
    s = serie(prog, met)
    atual = s[str(ANO)].dropna() if len(s) else s
    antes = s[str(ANO - 1)].dropna() if len(s) else s
    pm = mensal_proj(prog, met)
    cor = AZUL            # realizado em azul e projeção em laranja nas duas métricas (como na apresentação)
    fig = go.Figure()
    xm = lambda idx: [MESES[d.month - 1] for d in idx]   # noqa: E731
    if len(pm) and len(atual):
        x = xm([atual.index[-1]] + list(pm.index))
        base = [atual.iloc[-1]]
        fig.add_scatter(x=x + x[::-1], y=base + list(pm["s95"]) + (base + list(pm["i95"]))[::-1], fill="toself", mode="lines",
                        fillcolor="rgba(235,104,52,.12)", line=dict(width=0), name="faixa 95%", hoverinfo="skip")
        fig.add_scatter(x=x + x[::-1], y=base + list(pm["s80"]) + (base + list(pm["i80"]))[::-1], fill="toself", mode="lines",
                        fillcolor="rgba(235,104,52,.25)", line=dict(width=0), name="faixa 80%", hoverinfo="skip")
    if len(antes):
        fig.add_scatter(x=xm(antes.index), y=antes.values, mode="lines", name=str(ANO - 1),
                        line=dict(color=CINZA_CLARO, width=1.5, dash="dot"),
                        hovertemplate=f"{ANO - 1} · %{{x}}: %{{y:.2f}}<extra></extra>")
    bi = metas_bi(prog, met)
    if len(bi):
        bi = bi[bi.index.year == ANO]
        fig.add_scatter(x=xm(bi.index), y=bi.values, mode="lines+markers", name="meta mensal 100% (BI)",
                        line=dict(color=TINTA, width=1.2), marker=dict(symbol="square", size=6, color=TINTA),
                        hovertemplate="meta BI · %{x}: %{y:.2f}<extra></extra>")
    if len(atual):
        fig.add_scatter(x=xm(atual.index), y=atual.values, mode="lines+markers+text", name=f"realizado {ANO}",
                        line=dict(color=cor, width=2.5), marker=dict(size=7, color=cor),
                        text=[br(v, 1) for v in atual.values], textposition="top center", textfont=dict(size=10, color=cor),
                        hovertemplate=f"{ANO} · %{{x}}: %{{y:.2f}}<extra></extra>")
    if len(pm) and len(atual):
        x = xm([atual.index[-1]] + list(pm.index))
        fig.add_scatter(x=x, y=[atual.iloc[-1]] + list(pm["proj"]), mode="lines+markers+text", name="projeção",
                        line=dict(color=LARANJA, width=2, dash="dash"), marker=dict(size=[0] + [7] * len(pm), color=LARANJA),
                        text=[""] + [br(v, 2) for v in pm["proj"]], textposition="bottom center",
                        textfont=dict(size=10, color=LARANJA),
                        customdata=[["", ""]] + [[f"{br(a)}–{br(b)}", f"{br(c)}–{br(d)}"] for a, b, c, d in
                                                 zip(pm["i80"], pm["s80"], pm["i95"], pm["s95"])],
                        hovertemplate="projeção · %{x}: %{y:.2f}<br>faixa 80%: %{customdata[0]}<br>faixa 95%: %{customdata[1]}<extra></extra>")
    if r is not None and len(pm):
        xr = xm(pm.index)
        fig.add_scatter(x=xr, y=[r["nec100"]] * len(xr), mode="lines", name=f"média necessária p/ meta 100% ({br(r['nec100'])})",
                        line=dict(color=VERMELHO, width=1.5, dash="dash"),
                        hovertemplate=f"média necessária em {REST} para a meta 100%: {br(r['nec100'])}<extra></extra>")
    layout(fig, 340, legenda=True)
    fig.update_xaxes(categoryorder="array", categoryarray=MESES)
    fig.update_yaxes(tickformat=",.1f")
    st.plotly_chart(fig, config=CFG, key=chave)


def _chave_slug(txt):
    """Texto -> trecho seguro para chave de elemento ('Bom Dia Sábado' -> 'bom_dia_sabado')."""
    import re
    import unicodedata
    t = unicodedata.normalize("NFKD", str(txt)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def pagina_programas():
    if BASE.empty:
        st.warning("A base mensal está vazia: falta o arquivo dados/tv_mensal.csv no repositório. Suba a pasta dados/ "
                   "ou envie a planilha consolidada em ⚙ Atualizar dados (no rodapé).")
        return
    progs = [p for p in tv.PROGRAMAS if p in set(BASE["programa"])]
    if R:                       # a ficha mostra só faixas e programas que entram na projeção (o 7h às 24h fica de fora)
        progs = [p for p in progs if p in R["fech"].index.get_level_values(0)] or progs
    f = st.columns([2.2, 5])
    prog = st.segmented_control("Faixa ou programa", progs, default=progs[0], key="p2_prog", format_func=nome_p) or progs[0]
    st.markdown(f'<div class="vs" style="margin:-4px 0 6px">{nome_p(prog)} · {tv.DIAS_TXT.get(prog, "")}</div>', unsafe_allow_html=True)
    with st.container(key=f"ficha_{_chave_slug(prog)}"):        # novo programa = ficha nova: anel, números e linhas animam

        # ---- KPIs por métrica
        if R:
            lista, leituras, cards = [], [], ""
            for met in tv.METRICAS:
                r = linha(prog, met)
                if r is None:
                    continue
                sem = tv.semaforo(r["p100"])
                d, dl = "", ""
                vs = R.get("vs")
                if vs is not None and (prog, met) in vs.index:
                    dl = dpp(vs.loc[(prog, met), 'dp'])
                    d = f" · {dl} vs {ANT}"
                folga = r["proj_rest"] - r["nec100"]
                lista += [(f"{met} · acumulado até {CORTE:%d/%m}", br(r["acum"]), f"média de jan a {MESES[CORTE.month - 1]}/{ANO}", COR_MET[met]),
                          (f"{met} · fechamento {ANO}", br(r["fech"]), f"faixa 95%: {br(r['ic_inf'])}–{br(r['ic_sup'])}", COR_MET[met]),
                          (f"{met} · chance da meta 100% ({br(r['meta100'])})", tv.fmt_p(r["p100"]), f"{sem_html(sem)}{d}", COR_SEM[sem]),
                          (f"{met} · média necessária em {REST}", br(r["nec100"]),
                           f"projeção {br(r['proj_rest'])} · {'folga' if folga >= 0 else 'déficit'} de "
                           f"<span class='{'up' if folga >= 0 else 'down'}'>{sinal(folga)} pt</span>", COR_MET[met])]
                leituras.append(f"<b>{met}:</b> fecha em {br(r['fech'])} (faixa 95%: {br(r['ic_inf'])}–{br(r['ic_sup'])}); "
                                f"para a meta 100% ({br(r['meta100'])}) precisa de média {br(r['nec100'])} em {REST}, "
                                f"e a projeção é {br(r['proj_rest'])}. Chance: <b>{tv.fmt_p(r['p100'])}</b> ({sem.lower()}).")
                pct = max(0.0, min(100.0, float(r["p100"]) * 100))
                cor_f = SOBE if folga >= 0 else DESCE
                cards += (f'<div class="gcard" data-m="{met}" style="--c:{COR_SEM[sem]}"><div class="anel" style="--p:{pct:.1f}"><div class="meio">'
                          f'<div><div class="gv">{tv.fmt_p(r["p100"])}</div><div class="gl">chance da<br>meta 100%</div></div></div></div>'
                          f'<div class="gtxt"><div class="gk">{met} ({tv.SIGLA[met]}) · meta 100% = {br(r["meta100"])}</div>'
                          f'<div class="gf">fecha em <b>{br(r["fech"])}</b> <span style="color:{CINZA}; font-size:.78rem">'
                          f'({br(r["ic_inf"])}–{br(r["ic_sup"])})</span></div>'
                          f'<div>acumulado até {CORTE:%d/%m}: <b>{br(r["acum"])}</b></div>'
                          f'<div>{REST}: precisa de <b>{br(r["nec100"])}</b> · projeção <b>{br(r["proj_rest"])}</b> · '
                          f'<b style="color:{cor_f}">{"folga" if folga >= 0 else "déficit"} {sinal(folga)} pt</b></div>'
                          f'<div style="margin-top:6px"><span class="chip">{sem}</span>{(dl + " vs " + ANT) if dl else ""}</div></div></div>')
            _registra_kpis(lista)
            if cards:
                st.markdown(f'<div class="hero">{cards}</div>', unsafe_allow_html=True)

            # ---- gráficos do ano
            cols = st.columns(2)
            for col, met in zip(cols, tv.METRICAS):
                with col, cartao(f"{nome_p(prog)} · {met} ({tv.SIGLA[met]}) · {ANO}", f"realizado, projeção de {REST} e média necessária"):
                    grafico_ano(prog, met, f"v_ano_{met}")

            # ---- cenários de leitura rápida
            with cartao(f"Cenários de leitura rápida · se {REST} repetir…", "fechamento do ano em cada cenário e meta alcançada"):
                linhas = ""
                for met in tv.METRICAS:
                    r = linha(prog, met)
                    s = serie(prog, met)
                    if r is None or not len(s):
                        continue
                    atual = s[str(ANO)].dropna()
                    n, w = _exib(prog, met)
                    fech = lambda v: (r["acum"] * n + v * w.sum()) / (n + w.sum())   # noqa: E731
                    cen = [(f"pior mês de {ANO} ({rot_mes(atual.idxmin(), False)})", atual.min()),
                           (f"média de jan a {MESES[CORTE.month - 1]}", r["acum"]),
                           ("projeção (Combinação)", r["proj_rest"]),
                           (f"melhor mês de {ANO} ({rot_mes(atual.idxmax(), False)})", atual.max())]
                    for i, (rot, v) in enumerate(cen):
                        fv = fech(v)
                        nv = _nivel(fv, r)
                        corn = {"Meta 120%": COR_SEM["Provável"], "Meta 100%": COR_SEM["Provável"], "Meta 75%": COR_SEM["Indefinido"]}.get(nv, COR_SEM["Improvável"])
                        linhas += (f"<tr><td>{met if i == 0 else ''}</td><td>{rot}</td><td class='n'>{br(v)}</td>"
                                   f"<td class='n'><b>{br(fv)}</b></td><td style='color:{corn}; font-weight:600'>{nv}</td></tr>")
                st.markdown("<table class='rk'><tr><th>Métrica</th><th>Se a média de " + REST + " for…</th><th class='n'>média</th>"
                            "<th class='n'>fechamento</th><th>nível</th></tr>" + linhas + "</table>", unsafe_allow_html=True)
        else:
            st.info("Sem rodada de projeção carregada: o painel mostra só o histórico.")

def pagina_resultados():
    if not R:
        st.warning("Nenhuma rodada de projeção carregada.")
        return
    F = R["fech"]
    abas_r = st.tabs(["📋 Metas por programa", "🧪 Sensibilidade", "🎯 Acompanhamento do mês", "✅ Validação e backtest"])
    with abas_r[0]:
        met = st.segmented_control("Métrica", tv.METRICAS, default="Audiência", key="p3_met") or "Audiência"
        with cartao(f"Resultados detalhados · {met} ({tv.SIGLA[met]})",
                    f"acumulado até {CORTE:%d/%m}, fechamento projetado, média necessária e chance de cada meta"):
            linhas = ""
            for prog in tv.PROGRAMAS:
                if (prog, met) not in F.index:
                    continue
                r = F.loc[(prog, met)]
                linhas += (f"<tr><td><b>{prog}</b></td><td class='n'>{br(r['acum'])}</td>"
                           f"<td class='n'><b>{br(r['fech'])}</b> <span style='color:{CINZA}'>({br(r['ic_inf'])}–{br(r['ic_sup'])})</span></td>"
                           f"<td class='n'>{br(r['meta100'])}</td><td class='n'>{br(r['nec100'])}</td><td class='n'>{br(r['proj_rest'])}</td>"
                           + _cel_p(r["p75"]) + _cel_p(r["p100"]) + _cel_p(r["p120"]) + "</tr>")
            st.markdown(f"<div style='overflow-x:auto'><table class='rk'><tr><th>Faixa / programa</th><th class='n'>Acum. {CORTE:%d/%m}</th>"
                        f"<th class='n'>Fechamento (faixa 95%)</th><th class='n'>Meta 100%</th><th class='n'>Média nec. {REST}</th>"
                        f"<th class='n'>Média proj. {REST}</th><th class='n'>P(75%)</th><th class='n'>P(100%)</th><th class='n'>P(120%)</th></tr>"
                        f"{linhas}</table></div>", unsafe_allow_html=True)
            st.markdown('<div class="rodape">Verde ≥ 80% · amarelo 20–80% · vermelho &lt; 20%. Metas 75%, 100% e 120% do BI.</div>',
                        unsafe_allow_html=True)
    with abas_r[1]:
        # ---- sensibilidade
        sens = R.get("sens")
        if sens is not None:
            with cartao("Sensibilidade · chance da meta 100% mudando uma hipótese de cada vez",
                        "em vermelho: a hipótese muda a cor do semáforo"):
                cols = [c for c in sens.columns if c not in ("oficial", "p viés", "melhor individual") and "proj." not in str(c)]
                mostrar = st.toggle("Mostrar só as séries em que alguma hipótese muda a cor", value=False, key="p3_sens")
                linhas = ""
                for (prog, m), r in sens.iterrows():
                    of = r["oficial"]
                    muda = any(pd.notna(r[c]) and tv.semaforo(r[c]) != tv.semaforo(of) for c in cols)
                    if mostrar and not muda:
                        continue
                    cel = "".join(
                        "<td class='n' style='color:#8a8984'>—</td>" if pd.isna(r[c]) else
                        f"<td class='n' style='{'color:' + VERMELHO + '; font-weight:700' if tv.semaforo(r[c]) != tv.semaforo(of) else ''}'>{tv.fmt_p(r[c])}</td>"
                        for c in cols)
                    linhas += (f"<tr><td>{prog} · {'aud.' if m == 'Audiência' else 'share'}</td>"
                               f"<td class='n' style='background:{COR_SEM_CLARO[tv.semaforo(of)]}'><b>{tv.fmt_p(of)}</b></td>{cel}"
                               f"<td style='color:{CINZA}'>{r.get('melhor individual', '')}</td></tr>")
                cab = "".join(f"<th class='n'>{c}</th>" for c in cols)
                st.markdown(f"<div style='overflow-x:auto'><table class='rk'><tr><th>Série</th><th class='n'>Oficial</th>{cab}"
                            f"<th>Melhor modelo individual</th></tr>{linhas}</table></div>", unsafe_allow_html=True)
    with abas_r[2]:
        # ---- acompanhamento do último mês
        ac = R.get("acomp")
        c1, c2 = st.columns([3, 2])
        if ac is not None:
            mes_ac = R["meta"].get("mes_acomp", "último mês")
            col_proj = next((c for c in ac.columns if str(c).startswith("proj. ") and "pipeline" not in str(c)), None)
            with c1, cartao(f"{mes_ac.capitalize()}: projetado × realizado", "posição do realizado na distribuição projetada"):
                v = ac.reindex([(p, m) for p in tv.PROGRAMAS for m in tv.METRICAS if (p, m) in ac.index])[::-1]
                rot_y = [f"{p} · {'aud.' if m == 'Audiência' else 'share'}" for p, m in v.index]
                fig = go.Figure()
                fig.add_vrect(x0=2.5, x1=97.5, fillcolor="rgba(235,104,52,.10)", line_width=0, layer="below")
                fig.add_vrect(x0=10, x1=90, fillcolor="rgba(235,104,52,.16)", line_width=0, layer="below")
                fig.add_vline(x=50, line=dict(color=CINZA, width=1, dash="dot"))
                dentro = v["percentil"].between(.1, .9)
                fig.add_scatter(x=v["percentil"] * 100, y=rot_y, mode="markers",
                                marker=dict(size=10, color=[AZUL if d else VERMELHO for d in dentro]),
                                customdata=np.c_[[br(x) for x in v["realizado"]], [br(x) for x in v[col_proj]] if col_proj else [""] * len(v),
                                                 v["faixa 80%"].astype(str).str.replace(".", ","), v["posição"]],
                                hovertemplate="%{y}<br>realizado %{customdata[0]} · projetado %{customdata[1]}<br>faixa 80%: %{customdata[2]}"
                                              "<br>%{customdata[3]}<extra></extra>")
                layout(fig, 420).update_xaxes(range=[0, 100], ticksuffix="%", tickvals=[2.5, 10, 50, 90, 97.5], showgrid=False,
                                              title_text="percentil do realizado na projeção (faixa 80% = 10–90 · faixa 95% = 2,5–97,5)",
                                              title_font=dict(size=10))
                fig.update_yaxes(tickfont=dict(size=10))
                st.plotly_chart(fig, config=CFG, key="v_acomp")
            with c2:
                n = len(v)
                d80 = int(v["percentil"].between(.1, .9).sum())
                f95 = v[~v["percentil"].between(.025, .975)]
                kpis([("Dentro da faixa de 80%", f"{d80} de {n}", f"esperado ≈ {round(.8 * n)}", AZUL),
                      ("Fora da faixa de 95%", f"{len(f95)} de {n}",
                       (", ".join(f"{p} ({'aud.' if m == 'Audiência' else 'share'})" for p, m in f95.index) or "nenhuma") +
                       f" · esperado ≈ {max(1, round(.05 * n))}", VERMELHO)])
                erro_col = next((c for c in ac.columns if str(c).startswith("erro")), None)
                if erro_col:
                    txt = []
                    for m in tv.METRICAS:
                        e = ac.xs(m, level=1)[erro_col]
                        txt.append(f"<b>{m}:</b> erro médio {sinal(e.mean())} · {int((e > 0).sum())} de {len(e)} acima do projetado")
                    st.markdown('<div class="leitura">' + "<br>".join(txt) + "</div>", unsafe_allow_html=True)
    with abas_r[3]:
        # ---- validação
        mae = R.get("mae")
        if mae is not None:
            with cartao("Validação · erro médio absoluto (pt)", "reprojeções do passado, até 3 meses à frente"):
                mods = [c for c in ["Combinação", "Média 12m", "ETS(A,N,A)", "Nível local + sazonal + eventos", "AR(1) + sazonal + eventos"] if c in mae]
                v = mae.reindex([(p, m) for p in tv.PROGRAMAS for m in tv.METRICAS if (p, m) in mae.index])
                linhas = ""
                for (p, m), r in v.iterrows():
                    melhor = min(mods, key=lambda c: r[c] if pd.notna(r[c]) else 1e9)
                    linhas += (f"<tr><td>{p} · {'aud.' if m == 'Audiência' else 'share'}</td>" +
                               "".join(f"<td class='n' style='{'font-weight:700; color:' + SOBE if c == melhor else ''}'>{br(r[c])}</td>" for c in mods) + "</tr>")
                curto = {"Combinação": "Comb.", "Média 12m": "Méd. 12m", "ETS(A,N,A)": "ETS", "Nível local + sazonal + eventos": "Nív. local",
                         "AR(1) + sazonal + eventos": "AR(1)"}
                st.markdown("<div style='overflow-x:auto; max-height:360px'><table class='rk'><tr><th>Série</th>" +
                            "".join(f"<th class='n' title='{c}'>{curto[c]}</th>" for c in mods) + f"</tr>{linhas}</table></div>",
                            unsafe_allow_html=True)
                st.markdown('<div class="rodape">Em verde, o menor erro da série.</div>', unsafe_allow_html=True)

        bt = R.get("backtest")
        if bt is not None:
            with cartao("Backtest do fechamento anual", f"o mesmo procedimento aplicado em {CORTE:%d/%m} de anos anteriores"):
                col_err = "erro"
                dentro = bt["dentro da margem?"].astype(str).str.lower().eq("sim")
                kpis([("Fechamentos dentro da margem", f"{int(dentro.sum())} de {len(bt)}", "margem = meia-largura da faixa 95% atual", SOBE),
                      ("Erro médio absoluto · audiência", br(bt.loc[bt["metrica"] == "Audiência", col_err].abs().mean()), "pt", AZUL),
                      ("Erro médio absoluto · share", br(bt.loc[bt["metrica"] == "Share", col_err].abs().mean()), "pt", LARANJA)])
                t = bt.copy()
                t["série"] = t["programa"] + " · " + t["metrica"].map({"Audiência": "aud.", "Share": "share"})
                t = t[["série", "ano", "acum. jan–set" if "acum. jan–set" in t else t.columns[3], "projetado", "realizado", "erro",
                       "meia-largura IC95 atual", "dentro da margem?"]]
                tabela_html(t, indice=False,
                            destaque=lambda c, v: (f"color:{VERMELHO}; font-weight:700" if c == "dentro da margem?" and str(v).lower() == "não" else ""))


def pagina_diaria(faixa):
    rods, erros = carregar_diarias(_assinatura_diarias())
    lista = rods.get(faixa, [])
    secao(1, f"Faixa {faixa} · modelo diário",
          "combinação do modelo diário (regressão dinâmica dia a dia) com o modelo mensal · notebook da faixa")
    if not lista:
        st.info(f"Nenhuma rodada do **modelo diário** para a faixa **{faixa}**. Envie a planilha "
                f"`projecao_{ANO}_{faixa[0]}h24h_diario_AAAAMMDD.xlsx` em **⚙ Atualizar dados → Enviar uma rodada da projeção**.")
        return
    opcoes = [r["corte"] for r in lista]
    corte = st.selectbox("Rodada (dados até)", opcoes, format_func=lambda d: f"{d:%d/%m/%Y}", key=f"rd_{faixa}") if len(lista) > 1 else opcoes[0]
    r = next(x for x in lista if x["corte"] == corte)
    res, ano = r["res"], r["ano"] or ANO
    # ---- anéis: chance da meta 100% (audiência e share)
    cards, kp = "", []
    for met in ("Audiência", "Share"):
        if met not in res.index:
            continue
        x = res.loc[met]
        p = float(x.get("P(100%)", np.nan))
        sem = str(x.get("semáforo 100%", ""))
        cor = diario.semaforo_cor(sem)
        nec = x.get("média nec. 100% (dias restantes)")
        cards += (f'<div class="gcard" data-m="{met}" style="--c:{cor}"><div class="anel" style="--p:{max(0, min(100, p * 100)):.1f}"><div class="meio">'
                  f'<div><div class="gv">{tv.fmt_p(p)}</div><div class="gl">chance da<br>meta 100%</div></div></div></div>'
                  f'<div class="gtxt"><div class="gk">{faixa} · {met}</div>'
                  f'<div class="gf">fecha em <b>{br(x["fechamento"])}</b> <span style="color:{CINZA}; font-size:.78rem">'
                  f'({br(x["IC95 inf"])}–{br(x["IC95 sup"])})</span></div>'
                  f'<div>meta 100%: <b>{br(x["meta 100%"])}</b>' + (f' · precisa de <b>{br(nec)}</b> nos dias restantes' if pd.notna(nec) else "") +
                  f'</div><div>75%: {tv.fmt_p(x.get("P(75%)", np.nan))} · 120%: {tv.fmt_p(x.get("P(120%)", np.nan))}</div>'
                  f'<div style="margin-top:6px"><span class="chip">{sem}</span></div></div></div>')
        kp.append((f"{faixa} · {met} · chance da meta 100% (diário)", tv.fmt_p(p),
                   f"fechamento {br(x['fechamento'])} ({br(x['IC95 inf'])}–{br(x['IC95 sup'])}) · {sem}", cor))
    _registra_kpis(kp)
    st.markdown(f'<div class="hero">{cards}</div>', unsafe_allow_html=True)
    met = st.segmented_control("Métrica", ["Audiência", "Share"], default="Audiência", key=f"rdm_{faixa}") or "Audiência"
    col_s = "rat" if met == "Audiência" else "shr"
    c1, c2 = st.columns([1.2, 1])
    # ---- ano mês a mês: realizado + projeção com faixas
    with c1, cartao(f"{faixa} · {met} · {ano} mês a mês", f"realizado e projeção com faixas de 80% e 95% · rodada com dados até {corte:%d/%m/%Y}"):
        fig = go.Figure()
        serie = r["serie"]
        if serie is not None and col_s in serie:
            s_ = serie[serie.index.year == ano][col_s]
            fig.add_scatter(x=[rot_mes(m) for m in s_.index], y=s_.values, name=f"realizado {ano}", mode="lines+markers",
                            line=dict(color=COR_MET[met], width=2.6), hovertemplate="%{x}: %{y:.2f}<extra>realizado</extra>")
            s0 = serie[serie.index.year == ano - 1][col_s]
            fig.add_scatter(x=[rot_mes(m.replace(year=ano)) for m in s0.index], y=s0.values, name=str(ano - 1), mode="lines",
                            line=dict(color=CINZA, width=1.4, dash="dot"), hovertemplate="%{x}: %{y:.2f}<extra>" + str(ano - 1) + "</extra>")
        pm = r["mensal"][r["mensal"]["métrica"] == met].dropna(subset=["mes"])
        if len(pm):
            xs = [rot_mes(m) for m in pm["mes"]]
            for lo, hi, nome, alfa in (("IC95 inf", "IC95 sup", "faixa 95%", .12), ("IC80 inf", "IC80 sup", "faixa 80%", .22)):
                fig.add_scatter(x=xs, y=pm[hi], mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip")
                fig.add_scatter(x=xs, y=pm[lo], mode="lines", line=dict(width=0), fill="tonexty", name=nome,
                                fillcolor=f"rgba(235,104,52,{alfa})", hoverinfo="skip")
            fig.add_scatter(x=xs, y=pm["projeção"], name="projeção", mode="lines+markers", line=dict(color=LARANJA, width=2.4, dash="dash"),
                            hovertemplate="%{x}: %{y:.2f}<extra>projeção</extra>")
        if met in res.index:
            fig.add_hline(y=float(res.loc[met, "meta 100%"]), line=dict(color=TINTA2, dash="dot", width=1),
                          annotation_text=f"meta 100% · {br(res.loc[met, 'meta 100%'])}", annotation_position="top left")
        layout(fig, 330, legenda=True)
        fig.update_xaxes(categoryorder="array", categoryarray=[rot_mes(pd.Timestamp(ano, m, 1)) for m in range(1, 13)])
        st.plotly_chart(fig, config=CFG, key=f"v_rd_ano_{faixa}")
    # ---- caminho diário projetado
    with c2, cartao(f"{faixa} · {met} · dia a dia até dezembro", "projeção do modelo diário · fins de semana destacados"):
        d = r["diaria"]
        if col_s in d:
            fig = go.Figure()
            fim_sem = d.index.dayofweek >= 5
            fig.add_scatter(x=d.index, y=d[col_s], mode="lines", line=dict(color=COR_MET[met], width=1.6), name="projeção diária",
                            hovertemplate="%{x|%a %d/%m}: %{y:.2f}<extra></extra>")
            fig.add_scatter(x=d.index[fim_sem], y=d[col_s][fim_sem], mode="markers", name="sábado e domingo",
                            marker=dict(size=6, color=LARANJA), hovertemplate="%{x|%a %d/%m}: %{y:.2f}<extra>fim de semana</extra>")
            layout(fig, 330, legenda=True)
            dias_x = [x for x in pd.to_datetime(d.index) if x.day in (1, 15)]                  # datas em português
            fig.update_xaxes(tickvals=dias_x, ticktext=[f"{x.day} {tv.MESES[x.month - 1]}" for x in dias_x])
            fig.update_traces(xhoverformat="%d/%m/%Y")
            st.plotly_chart(fig, config=CFG, key=f"v_rd_dia_{faixa}")
    # ---- composição da projeção, efeitos, dia da semana, validação
    c1, c2 = st.columns(2)
    comp = r["comp"]
    if comp is not None:
        sfx = "aud" if met == "Audiência" else "shr"
        cols = [c for c in ("dias realizados", f"parcial {sfx}", f"diário {sfx}", f"mensal {sfx}", f"comb {sfx}") if c in comp]
        with c1, cartao("Como a projeção de cada mês é montada", "dias já realizados + projeção do diário e do mensal · combinação = média dos dois"):
            t = comp[cols].copy()
            t.columns = [c.replace(f" {sfx}", "").replace("comb", "combinação") for c in cols]
            t.index.name = "mês"
            for c in t.columns:
                t[c] = [("" if pd.isna(v) else (f"{int(v)}" if c == "dias realizados" else br(v))) for v in t[c]]
            tabela_html(t, numericas=list(t.columns))
    ef = r["efeitos"]
    with c2:
        if ef is not None and "audiência (pts, aprox.)" in ef:
            e = ef["audiência (pts, aprox.)"].dropna().sort_values()
            with cartao("O que move a audiência", "efeito médio na audiência do dia, em pontos, estimado no modelo diário"):
                fig = go.Figure(go.Bar(y=[str(i) for i in e.index], x=e.values, orientation="h",
                                       marker_color=[SOBE if v > 0 else DESCE for v in e.values],
                                       text=[sinal(v, 2) for v in e.values], textposition="outside", cliponaxis=False,
                                       hovertemplate="<b>%{y}</b>: %{x:+.2f} pt<extra></extra>"))
                layout(fig, 70 + 26 * len(e))
                fig.update_xaxes(zeroline=True, zerolinecolor=EIXO)
                st.plotly_chart(fig, config=CFG, key=f"v_rd_ef_{faixa}")
    c1, c2 = st.columns(2)
    dsem = r["dsem"]
    with c1:
        if dsem is not None and "audiência (pts, aprox.)" in dsem:
            with cartao("Dia da semana", "efeito na audiência do dia vs segunda-feira, em pontos"):
                v = dsem["audiência (pts, aprox.)"]
                fig = go.Figure(go.Bar(x=["segunda"] + [str(i) for i in v.index], y=[0] + list(v.values),
                                       marker_color=[CINZA] + [SOBE if x > 0 else DESCE for x in v.values],
                                       hovertemplate="%{x}: %{y:+.2f} pt<extra></extra>"))
                layout(fig, 280)
                fig.update_yaxes(zeroline=True, zerolinecolor=EIXO)
                st.plotly_chart(fig, config=CFG, key=f"v_rd_dsem_{faixa}")
    val = r["val"]
    with c2:
        if val is not None and isinstance(val.index, pd.MultiIndex):
            col = f"{'aud' if met == 'Audiência' else 'shr'} |erro| médio"
            if col in val:
                t = val[col].unstack("modelo").reindex(list(dict.fromkeys(val.index.get_level_values(0))))
                with cartao("Validação · erro médio por horizonte", f"{met} · |erro| médio em pontos nos últimos meses (corte no mesmo dia do mês)"):
                    fig = go.Figure()
                    for mo, cor in (("mensal", CINZA_CLARO), ("diário", AZUL), ("comb", LARANJA)):
                        if mo in t:
                            fig.add_bar(x=[str(i) for i in t.index], y=t[mo].values, name="combinação" if mo == "comb" else mo, marker_color=cor,
                                        hovertemplate="%{x}: %{y:.3f} pt<extra>" + mo + "</extra>")
                    layout(fig, 280, legenda=True).update_layout(barmode="group")
                    st.plotly_chart(fig, config=CFG, key=f"v_rd_val_{faixa}")
    if r["cmp"] is not None and len(r["cmp"]):
        with cartao("Comparação com a rodada anterior", "projeção e chance antes e agora"):
            t = r["cmp"].copy()
            if "item" in t:                                       # chances em %, como no resto do painel
                eh_p = t["item"].astype(str).str.startswith("P(")
                for c in ("anterior", "atual", "diferença"):
                    if c in t:
                        t[c] = [(f"{sinal(v * 100, 1)} p.p." if c == "diferença" else f"{br(v * 100, 1)}%") if p_ and pd.notna(v)
                                else (sinal(v) if c == "diferença" and pd.notna(v) else (br(v) if pd.notna(v) else ""))
                                for v, p_ in zip(t[c], eh_p)]
                t["item"] = t["item"].astype(str).str.replace("P(meta 100%)", "chance da meta 100%", regex=False)
            tabela_html(t, indice=False, numericas=[c for c in ("anterior", "atual", "diferença") if c in t])
    if erros:
        st.caption("Planilhas do modelo diário com problema: " + "; ".join(f"{k} ({v})" for k, v in erros.items()))


def _aba_projecoes():
    # a aba é longa: uma escolha no topo mostra só a parte que a pessoa quer ver (o PDF e os testes mostram todas)
    partes = ["Faixa · modelo diário", "Metas dos programas"] + (["Ficha do programa", "Resultados detalhados"] if R else [])
    if st.session_state.get("proj_parte") not in partes:
        st.session_state.pop("proj_parte", None)
    parte = st.segmented_control("Parte da aba", partes, default=partes[0], key="proj_parte", label_visibility="collapsed",
                                 help="A aba é dividida em partes para ficar mais leve: escolha a que quer ver.") or partes[0]
    ver = lambda i: TODAS_AS_ABAS or parte == partes[i]
    if ver(0):
        with st.container(key=f"diario_{_chave_slug(faixa_atual())}"):   # trocar a faixa remonta a seção (anima de novo)
            pagina_diaria(faixa_atual())                 # ① faixa escolhida: modelo diário
        st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
    if ver(1):
        pagina_visao()                                   # ② programas: modelo mensal
    if R and ver(2):
        st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
        secao(3, "Ficha do programa", "acumulado, fechamento, chance e o que precisa acontecer até dezembro")
        pagina_programas()
    if R and ver(3):
        st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
        secao(4, "Resultados detalhados dos programas", "tabelas, sensibilidade, acompanhamento do último mês e validação do método")
        pagina_resultados()


with paginas[ABAS.index("Projeções e metas")], _remonta("Projeções e metas"):
    st.session_state["_aba_atual"] = "Projeções e metas"
    if _calcula("Projeções e metas"):
        _aba_segura("Projeções e metas", _aba_projecoes)

# =================================================================================== PÁGINA · CONCORRÊNCIA
ARQ_CONC = os.path.join("dados", "tv_concorrencia.csv")
CORES_CONC = ["#eb6834", "#7b5cff", "#1baf7a", "#e87ba4", "#eda100", "#00a3a3", "#c0504d", "#8c564b"]


@st.cache_data(show_spinner=False)
def carregar_conc(assinatura=None):
    if _banco_ativo():
        d = banco.ler("tv_concorrencia").reindex(columns=concorrencia.COLUNAS)
    elif os.path.exists(ARQ_CONC):
        d = concorrencia.ler_csv(ARQ_CONC)
    else:
        d = pd.DataFrame(columns=concorrencia.COLUNAS)
    d["mes"] = pd.to_datetime(d["mes"])
    for c in ("rat", "shr"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d


def _assinatura_conc():
    if _banco_ativo():
        return ("banco",) + banco.assinatura(["tv_concorrencia"])
    return (os.path.getmtime(ARQ_CONC), os.path.getsize(ARQ_CONC)) if os.path.exists(ARQ_CONC) else ()


def _prepara_tabelas_novas():
    """Tabelas que entraram depois da 1ª versão (concorrência e futebol): se faltarem no banco, o painel tenta criá-las uma
    vez (só elas; as outras não são tocadas). Sem permissão de criar tabelas, fica o aviso para a TI, com o erro do banco."""
    if not _banco_ativo() or st.session_state.get("_tabelas_novas_ok"):
        return None
    if uso is not None and uso.DESLIGADO:
        nomes = ["tv_concorrencia", "tv_futebol"]
    else:
        nomes = ["tv_concorrencia", "tv_futebol", "painel_uso"]
    try:
        st.session_state["_tabelas_novas_ok"] = True          # tenta uma vez por sessão
        if uso is not None:                    # no máximo 5 s e uma vez por servidor: se o banco segurar, o painel segue
            criadas = uso.criar_tabelas_uma_vez(banco, nomes, 5)
            if criadas is None:
                return "o banco não respondeu em 5 s ao criar as tabelas novas (o painel seguiu sem elas)"
        else:
            criadas = banco.criar_se_faltar(nomes)
        if criadas:
            registra("banco.criar_tabelas", recurso_tipo="banco", detalhe=", ".join(criadas))
            st.cache_data.clear()
        return None
    except Exception as ex:
        return f"{ex.__class__.__name__}: {str(ex).splitlines()[0][:220]}"


_ERRO_CRIAR = _prepara_tabelas_novas()


def _msg_tabela(nome, erro):
    det = f" Erro do banco: `{erro}`." if erro else ""
    cria = f" Tentativa de criar a tabela: `{_ERRO_CRIAR}`." if _ERRO_CRIAR else ""
    return (f"A tabela **{nome}** ainda não existe no banco ou não pôde ser lida.{det}{cria} A TI pode criá-la com "
            "`python carga_banco.py --url \"...\" --criar --apenas-criar` ou liberar ao painel a permissão de criar tabelas.")


try:
    CONC, _ERRO_CONC = carregar_conc(_assinatura_conc()), None
except Exception as _ex:                      # tabela ainda não criada no banco: a aba avisa, o resto do painel segue
    CONC, _ERRO_CONC = pd.DataFrame(columns=concorrencia.COLUNAS), f"{_ex.__class__.__name__}: {str(_ex).splitlines()[0][:220]}"


def cor_emissora(e, ordem):
    if e == concorrencia.TV_BAHIA:
        return AZUL
    if e == concorrencia.OUTRAS:
        return CINZA
    outras = [x for x in ordem if x not in (concorrencia.TV_BAHIA, concorrencia.OUTRAS)]
    return CORES_CONC[outras.index(e) % len(CORES_CONC)] if e in outras else CINZA


def rot_recorte(r):
    return r if r in diario.FAIXAS else f"Horário do {r}"


def _onde(rec):
    """'na faixa 6h às 24h' ou 'no horário do BATV' (o nome do programa fica como está)."""
    return f"na faixa {rec}" if rec in diario.FAIXAS else f"no horário do {rec}"


def _medalha(pos):
    return f"<span class='med m{pos}'>{pos}º</span>" if pos <= 3 else f"<span class='med' style='color:{TINTA2}'>{pos}º</span>"


def pagina_concorrencia():
    if CONC.empty:
        secao(1, "Concorrência", "audiência e share de cada emissora, por faixa e por horário dos programas")
        msg = _msg_tabela("tv_concorrencia", _ERRO_CONC) if _ERRO_CONC else "Ainda não há dados de concorrência."
        st.info(msg + " Baixe a planilha modelo, preencha com o ranking de emissoras do Instar e envie em "
                      "**⚙ Atualizar dados → 7 · Concorrência**, no rodapé.")
        st.download_button("⬇️ Baixar planilha modelo", concorrencia.modelo_xlsx(), "modelo_concorrencia_tv.xlsx",
                           key="cc_modelo_vazio")
        return
    recs = [r for r in tv.PROGRAMAS if r in set(CONC["recorte"])]
    f = st.columns([1.5, 1.1, 2.9, 2.0])
    padrao = faixa_atual() if faixa_atual() in recs else recs[0]
    if st.session_state.get("cc_rec") not in recs:
        st.session_state["cc_rec"] = padrao
    rec = f[0].selectbox("Recorte", recs, key="cc_rec", format_func=rot_recorte,
                         help="A faixa inteira ou o horário de um programa local (o que cada emissora marcou naquele horário).")
    met = f[1].selectbox("Métrica", ["Share", "Audiência"], key="cc_met", format_func=lambda m: f"{m} ({tv.SIGLA[m]})")
    col, un, suf = ("shr", "p.p.", "%") if met == "Share" else ("rat", "pt", "")
    D = CONC[CONC["recorte"] == rec]
    ult = D["mes"].max()
    ordem = list(D[D["mes"] == ult].sort_values("shr", ascending=False)["emissora"])
    ordem += [e for e in D["emissora"].unique() if e not in ordem]
    todas = [e for e in ordem]
    chave_ems = "cc_ems_" + _chave_slug(rec)
    ems = f[2].multiselect("Emissoras", todas, default=todas, key=chave_ems, placeholder="Escolha as emissoras")
    meses = sorted(D["mes"].unique())
    p0, p1 = f[3].select_slider("Período", options=meses, value=(meses[max(0, len(meses) - 13)], meses[-1]),
                                format_func=rot_mes, key="cc_per")
    st.session_state["_filtros_cc_txt"] = (f"Concorrência · {rot_recorte(rec)} · {met.lower()} · {rot_mes(p0)} a {rot_mes(p1)}")
    if not ems:
        st.warning("Escolha ao menos uma emissora.")
        return
    P = D[(D["mes"] >= p0) & (D["mes"] <= p1) & D["emissora"].isin(ems)]
    piv = P.pivot_table(index="mes", columns="emissora", values=col).reindex(columns=[e for e in ordem if e in ems])
    rank_ems = [e for e in ordem if e != concorrencia.OUTRAS]
    U = D[D["mes"] == ult].set_index("emissora")
    A = D[D["mes"] == ult - pd.DateOffset(years=1)].set_index("emissora")
    tvb = concorrencia.TV_BAHIA

    # ---- 1. posição no último mês
    secao(1, "Posição no último mês", f"{rot_recorte(rec)} · {rot_mes(ult)} · {met.lower()}")
    pos_lista = [e for e in U.sort_values(col, ascending=False).index if e != concorrencia.OUTRAS]
    vice = next((e for e in pos_lista if e != tvb), None)
    lista = []
    if tvb in U.index:
        pos = pos_lista.index(tvb) + 1
        s_tvb = D[D["emissora"] == tvb].set_index("mes")[col].sort_index()
        lista.append((f"{tvb} · {rot_mes(ult)}", f"{br(U.loc[tvb, col])}{suf}",
                      f"<b>{pos}º</b> de {len(pos_lista)} · " + _dpt(U.loc[tvb, col], A[col].get(tvb)).replace(" pt", f" {un}")
                      + f" vs {rot_mes(ult - pd.DateOffset(years=1))}", AZUL, s_tvb.iloc[-13:].tolist()))
    if vice:
        s_v = D[D["emissora"] == vice].set_index("mes")[col].sort_index()
        lista.append((f"{'Vice' if pos_lista[0] == tvb else 'Líder'} · {vice}", f"{br(U.loc[vice, col])}{suf}",
                      _dpt(U.loc[vice, col], A[col].get(vice)).replace(" pt", f" {un}") + f" vs {rot_mes(ult - pd.DateOffset(years=1))}",
                      cor_emissora(vice, ordem), s_v.iloc[-13:].tolist()))
    if tvb in U.index and vice:
        van = U.loc[tvb, col] - U.loc[vice, col]
        van_a = (A[col].get(tvb) - A[col][[e for e in A.index if e not in (tvb, concorrencia.OUTRAS)]].max()
                 if tvb in A.index and len(A) > 1 else None)
        hist = []
        for m_, g in D.groupby("mes"):
            g = g.set_index("emissora")[col]
            if tvb in g.index and len(g.drop([tvb, concorrencia.OUTRAS], errors="ignore")):
                hist.append(g[tvb] - g.drop([tvb, concorrencia.OUTRAS], errors="ignore").max())
        lista.append(("Vantagem sobre a 2ª" if van >= 0 else "Distância para a líder", f"{sinal(van)} {un}",
                      (_dpt(van, van_a).replace(" pt", f" {un}") + " vs um ano antes") if van_a is not None else "–",
                      VERDE if van >= 0 else VERMELHO, hist[-13:]))
    conc_soma = U.drop([tvb, concorrencia.OUTRAS], errors="ignore")[col].sum()
    lista.append(("Concorrentes somadas", f"{br(conc_soma)}{suf}", f"{len(U.drop([tvb, concorrencia.OUTRAS], errors='ignore'))} emissoras"
                  + (f" · outras: {br(U.loc[concorrencia.OUTRAS, col])}{suf}" if concorrencia.OUTRAS in U.index else ""), CINZA))
    kpis(lista)
    frases = []
    if tvb in U.index and vice:
        if pos_lista[0] == tvb:
            frases.append(f"A <b>{tvb}</b> lidera {_onde(rec)} "
                          f"em {rot_mes(ult)}, com <b>{br(U.loc[tvb, col])}{suf}</b> de {met.lower()}: "
                          f"{br(abs(van))} {un} acima da <b>{vice}</b>.")
        else:
            frases.append(f"Em {rot_mes(ult)}, a <b>{pos_lista[0]}</b> lidera {_onde(rec)} com "
                          f"<b>{br(U.loc[pos_lista[0], col])}{suf}</b>; a {tvb} está {br(abs(van))} {un} abaixo.")
        if van_a is not None:
            d = van - van_a
            if abs(d) >= .005:
                frases.append(f"A vantagem sobre a 2ª colocada {'aumentou' if d > 0 else 'diminuiu'}: {'alta' if d > 0 else 'queda'} de "
                              f"{br(abs(d))} {un} vs {rot_mes(ult - pd.DateOffset(years=1))}.")
    var = [(e, U.loc[e, col] - A.loc[e, col]) for e in rank_ems if e in U.index and e in A.index and e != tvb]
    if var:
        e_up = max(var, key=lambda x: x[1])
        e_dn = min(var, key=lambda x: x[1])
        if e_up[1] > 0:
            frases.append(f"Entre as concorrentes, a maior alta vs um ano antes foi da <b>{e_up[0]}</b> ({sinal(e_up[1])} {un})"
                          + (f"; a maior queda, da <b>{e_dn[0]}</b> ({sinal(e_dn[1])} {un})." if e_dn[1] < 0 else "."))
    if frases:
        with cartao("Resumo", f"{rot_recorte(rec)} · {rot_mes(ult)}"):
            st.markdown('<ul class="resumo">' + "".join(
                f'<li><span class="ic {_icone_resumo(f_)[1]}">{_icone_resumo(f_)[0]}</span><span>{f_}</span></li>' for f_ in frases)
                + "</ul>", unsafe_allow_html=True)

    # ---- 2. evolução
    secao(2, "Evolução", f"{rot_mes(p0)} a {rot_mes(p1)} · emissoras selecionadas")
    c1, c2 = st.columns([1.35, 1])
    with c1, cartao(f"{met} por emissora", f"{tv.SIGLA[met]} · {rot_recorte(rec)}"):
        fig = go.Figure()
        x = [rot_mes(m) for m in piv.index]
        for e in piv.columns:
            destaque = e == tvb
            fig.add_scatter(x=x, y=piv[e].values, name=e, mode="lines+markers",
                            line=dict(color=cor_emissora(e, ordem), width=3.2 if destaque else 1.8,
                                      dash="dot" if e == concorrencia.OUTRAS else "solid"),
                            marker=dict(size=6 if destaque else 4),
                            hovertemplate=f"<b>{e}</b> · %{{x}}: %{{y:.2f}}{suf}<extra></extra>")
        layout(fig, 330, legenda=True)
        fig.update_xaxes(tickangle=-45 if len(x) > 8 else 0, tickfont=dict(size=10))
        st.plotly_chart(fig, config=CFG, key="cc_linhas")
    with c2, cartao("Divisão do share", f"Shr% · {rot_recorte(rec)} · cada barra soma o total enviado"):
        ps = P.pivot_table(index="mes", columns="emissora", values="shr").reindex(columns=[e for e in ordem if e in ems])
        fig = go.Figure()
        for e in ps.columns:
            fig.add_bar(x=[rot_mes(m) for m in ps.index], y=ps[e].values, name=e, marker_color=cor_emissora(e, ordem),
                        hovertemplate=f"<b>{e}</b> · %{{x}}: %{{y:.1f}}%<extra></extra>")
        layout(fig, 330, legenda=True).update_layout(barmode="stack", bargap=.18)
        fig.update_yaxes(ticksuffix="%", tickformat=",.0f")
        fig.update_xaxes(tickangle=-45 if len(ps) > 8 else 0, tickfont=dict(size=10))
        st.plotly_chart(fig, config=CFG, key="cc_divisao")

    # ---- 3. vantagem e ranking
    secao(3, "Vantagem e ranking", "a TV Bahia contra a 2ª colocada mês a mês e o ranking do último mês")
    c2, c1 = st.columns([1.1, 1])                  # ranking à esquerda, vantagem à direita
    with c1, cartao("Vantagem sobre a 2ª colocada", f"{tv.SIGLA[met]} da TV Bahia − melhor concorrente, em {un}"):
        xs, ys, quem = [], [], []
        for m_ in piv.index:
            g = D[D["mes"] == m_].set_index("emissora")[col]
            rivais = g.drop([tvb, concorrencia.OUTRAS], errors="ignore")
            if tvb in g.index and len(rivais):
                xs.append(rot_mes(m_)); ys.append(g[tvb] - rivais.max()); quem.append(rivais.idxmax())
        fig = go.Figure()
        fig.add_bar(x=xs, y=ys, marker_color=[VERDE if v >= 0 else VERMELHO for v in ys], customdata=quem,
                    text=[sinal(v, 1) for v in ys], textposition="outside", textfont=dict(size=9), cliponaxis=False,
                    hovertemplate="%{x}: %{y:+.2f} " + un + " vs %{customdata}<extra></extra>")
        layout(fig, 300)
        fig.update_xaxes(tickangle=-45 if len(xs) > 8 else 0, tickfont=dict(size=10))
        st.plotly_chart(fig, config=CFG, key="cc_vantagem")
    with c2, cartao(f"Ranking · {rot_mes(ult)}", f"{rot_recorte(rec)} · Δ vs {rot_mes(ult - pd.DateOffset(years=1))}"):
        def _d(a, b, u):
            if b is None or pd.isna(b) or pd.isna(a):
                return "<td class='n' style='color:#8a8984'>–</td>"
            return f"<td class='n' style='color:{SOBE if a > b else DESCE}'>{sinal(a - b)}</td>"
        mx = U["shr"].max() or 1
        linhas = ""
        ordem_rk = [e for e in U.sort_values(col, ascending=False).index if e != concorrencia.OUTRAS]
        ordem_rk += [concorrencia.OUTRAS] if concorrencia.OUTRAS in U.index else []        # o agregado vai sempre por último
        for k, e in enumerate(ordem_rk):
            eh_outras = e == concorrencia.OUTRAS
            pos = "" if eh_outras else _medalha(pos_lista.index(e) + 1)
            barra = (f"<div style='height:8px; width:{U.loc[e, 'shr'] / mx * 100:.0f}%; background:{cor_emissora(e, ordem)}; "
                     f"border-radius:4px'></div>")
            estilo = f" style='background:{REALCE}'" if e == tvb else ""
            linhas += (f"<tr{estilo}><td>{pos}</td><td><span style='color:{cor_emissora(e, ordem)}'>■</span> "
                       f"{'<b>' + e + '</b>' if e == tvb else e}</td>"
                       f"<td class='n'>{br(U.loc[e, 'rat'])}</td>{_d(U.loc[e, 'rat'], A['rat'].get(e), 'pt')}"
                       f"<td class='n'><b>{br(U.loc[e, 'shr'])}%</b></td>{_d(U.loc[e, 'shr'], A['shr'].get(e), 'p.p.')}"
                       f"<td style='min-width:70px'>{barra}</td></tr>")
        st.markdown("<div style='overflow-x:auto'><table class='rk'><tr><th></th><th>Emissora</th><th class='n'>Aud.</th>"
                    "<th class='n'>Δ aud.</th><th class='n'>Share</th><th class='n'>Δ share</th><th></th></tr>"
                    f"{linhas}</table></div>", unsafe_allow_html=True)

    # ---- 4. por horário
    U_all = CONC[CONC["mes"] == ult]
    recs_u = [r for r in tv.PROGRAMAS if r in set(U_all["recorte"])]
    if len(recs_u) > 1:
        secao(4, "Por horário", f"todos os recortes em {rot_mes(ult)} · onde a TV Bahia é mais forte e onde a disputa aperta")
        c1, c2 = st.columns([1.25, 1])
        mat = U_all.pivot_table(index="recorte", columns="emissora", values=col).reindex(index=recs_u)
        cols_m = [e for e in ordem if e in mat.columns] + [e for e in mat.columns if e not in ordem]
        mat = mat[cols_m]
        with c1, cartao(f"{met} por horário e emissora", f"{tv.SIGLA[met]} · {rot_mes(ult)}"):
            fig = go.Figure(go.Heatmap(z=mat.values, x=cols_m, y=[rot_recorte(r) for r in mat.index], colorscale=SEQ,
                                       text=[[br(v) if pd.notna(v) else "" for v in linha] for linha in mat.values],
                                       texttemplate="%{text}", textfont=dict(size=10), showscale=False, xgap=2, ygap=2,
                                       hovertemplate="%{y} · %{x}: %{z:.2f}" + suf + "<extra></extra>"))
            layout(fig, 40 + 28 * len(recs_u))
            fig.update_yaxes(autorange="reversed", tickformat="", gridcolor="rgba(0,0,0,0)")
            fig.update_xaxes(side="top", tickfont=dict(size=10))
            st.plotly_chart(fig, config=CFG, key="cc_calor")
        with c2, cartao("Vantagem por horário", f"TV Bahia − melhor concorrente · {un} · {rot_mes(ult)}"):
            itens = []
            for r in recs_u:
                g = U_all[U_all["recorte"] == r].set_index("emissora")[col]
                rivais = g.drop([tvb, concorrencia.OUTRAS], errors="ignore")
                if tvb in g.index and len(rivais):
                    itens.append((rot_recorte(r), g[tvb] - rivais.max(), rivais.idxmax()))
            itens.sort(key=lambda x: x[1])
            fig = go.Figure()
            fig.add_bar(y=[i[0] for i in itens], x=[i[1] for i in itens], orientation="h", customdata=[i[2] for i in itens],
                        marker_color=[VERDE if i[1] >= 0 else VERMELHO for i in itens],
                        text=[sinal(i[1], 1) for i in itens], textposition="outside", textfont=dict(size=10), cliponaxis=False,
                        hovertemplate="%{y}: %{x:+.2f} " + un + " vs %{customdata}<extra></extra>")
            layout(fig, 40 + 28 * len(itens))
            fig.update_yaxes(tickformat="")
            st.plotly_chart(fig, config=CFG, key="cc_van_horario")
    st.markdown(f'<div class="rodape">Fonte: Kantar IBOPE (Instar), ranking de emissoras · TT Domicílios · Grande Salvador. '
                f'Recorte "Horário do programa" = o que cada emissora marcou no horário daquele programa local. '
                f'"{concorrencia.OUTRAS}" agrega TV paga e demais canais e fica fora do ranking.</div>', unsafe_allow_html=True)


with paginas[ABAS.index("Concorrência")], _remonta("Concorrência"):
    st.session_state["_aba_atual"] = "Concorrência"
    if _calcula("Concorrência"):
        _aba_segura("Concorrência", pagina_concorrencia, indice=True)


# =================================================================================== PÁGINA · FUTEBOL
ARQ_FUT = os.path.join("dados", "tv_futebol.csv")
COR_FUT = {futebol.TVB: AZUL, "Record": "#eb6834", "SBT": "#1baf7a", "Band": "#eda100", "TVE Bahia": "#00a3a3",
           "OCP": "#9aa3b5", "Sem referência": "#c7ccd6", "TLE (total ligados)": "#52514e"}
CURTO_COMP = {futebol.SERIE_A: "Série A", futebol.SELECAO: "Seleção", futebol.SELECAO_F: "Seleção fem.",
              futebol.COPA: "Copa (outras)", futebol.OUTROS: "Outros campeonatos", futebol.PRE_POS: "Pré/pós-jogo e VT"}


@st.cache_data(show_spinner=False)
def carregar_fut(assinatura=None):
    if _banco_ativo():
        d = banco.ler("tv_futebol").reindex(columns=futebol.COLUNAS)
    elif os.path.exists(ARQ_FUT):
        d = futebol.ler_csv(ARQ_FUT)
    else:
        d = pd.DataFrame(columns=futebol.COLUNAS)
    d["data"] = pd.to_datetime(d["data"])
    d["valor"] = pd.to_numeric(d["valor"], errors="coerce")
    d["hora_inicio"] = d["hora_inicio"].astype(str).str[:5]
    return futebol.normaliza_partidas(d)              # "(SBT)" da planilha convertida não duplica a transmissão


def _assinatura_fut():
    if _banco_ativo():
        return ("banco",) + banco.assinatura(["tv_futebol"])
    return (os.path.getmtime(ARQ_FUT), os.path.getsize(ARQ_FUT)) if os.path.exists(ARQ_FUT) else ()


try:
    FUT, _ERRO_FUT = carregar_fut(_assinatura_fut()), None
except Exception as _ex:                      # tabela ainda não criada no banco: a aba avisa, o resto do painel segue
    FUT, _ERRO_FUT = pd.DataFrame(columns=futebol.COLUNAS), f"{_ex.__class__.__name__}: {str(_ex).splitlines()[0][:220]}"


def _dmy(d):
    return f"{d:%d/%m/%y}"


def _partida_html(p):
    return html_esc(str(p)).replace(" X ", " <span style='opacity:.55'>×</span> ")


def _nome_quadro(q):
    """'FUT ELIMINAT COPA MUNDO VIVO' -> 'Eliminat Copa Mundo' (o Instar repete FUT e VIVO em todos os quadros)."""
    t = re.sub(r"^FUT\s+|\s+VIVO$", "", str(q or "").strip(), flags=re.I)
    return t.title().replace(" Do ", " do ").replace(" Da ", " da ").replace(" De ", " de ")


def _media_por(J, chave, emissoras):
    """Médias no estilo do BI: emissora transmissora = média do valor nos jogos que ela transmitiu; OCP, sem referência e
    TLE = média da coluna em todos os jogos do filtro. Devolve {emissora: Series(índice = chave)}."""
    out = {}
    for e in emissoras:
        if e in futebol.AGREGADOS:
            if e in J.columns:
                out[e] = J.groupby(chave)[e].mean()
        else:
            x = J[J["transmissora"] == e]
            if len(x):
                out[e] = x.groupby(chave)["valor"].mean()
    return out




def _time_fmt(t):
    """Nome do time ou seleção para exibir (com acentos; "2T" vira "(2º tempo)")."""
    if identidade_times is None:
        return " ".join(w.capitalize() for w in str(t).split())
    return identidade_times.nome(t)


def _times(partida):
    p = [x.strip() for x in re.split(r"\s+X\s+", str(partida).upper(), maxsplit=1)]
    return (p[0], p[1]) if len(p) == 2 else (str(partida), "")


def _selo(time, tam=34):
    """Bandeira da seleção ou selo com as cores e listras do uniforme do clube, com a sigla em branco."""
    if identidade_times is None:                 # sem o identidade_times.py: selo simples com as iniciais
        ini = html_esc("".join(w[0] for w in str(time).split()[:3]).upper())
        return (f'<span style="display:inline-grid; place-items:center; width:{tam}px; height:{tam}px; border-radius:50%; '
                f'background:#5b6b7f; color:#fff; font-weight:800; font-size:{tam * .34:.0f}px">{ini}</span>')
    return identidade_times.selo(time, tam)


def _partida_txt(partida):
    """'BAHIA X VITORIA BA' -> 'Bahia × Vitória' (pré-jogo e afins ficam como vieram)."""
    a, b = _times(partida)
    return f"{_time_fmt(a)} × {_time_fmt(b)}" if b else str(partida)


def _partida_selos(partida, tam=20):
    a, b = _times(partida)
    if not b:
        return html_esc(str(partida))
    return (f'{_selo(a, tam)}{html_esc(_time_fmt(a))} <span style="opacity:.5">×</span> {_selo(b, tam)}{html_esc(_time_fmt(b))}')


def _tambem(r, met, curto=False):
    """Selo das outras emissoras que transmitiram a mesma partida no mesmo horário ('📺 também na SBT · 8,31')."""
    outras = r.get("simultanea") if hasattr(r, "get") else None
    if not isinstance(outras, list) or not outras:
        return ""
    suf = "%" if met == "Share" else ""
    txt = " · ".join(f"{e.replace(' (Globo)', '')}{'' if curto else ' ' + br(v) + suf}" for e, v in outras)
    return (f'<span class="fu-tambem" title="A mesma partida, no mesmo horário, também passou em: {html_esc(txt)}">'
            f'📺 também {"na" if len(outras) == 1 else "em"} {html_esc(txt)}</span>')


def _chip_em(e):
    return f'<span class="fu-chip" style="--ec:{COR_FUT.get(e, CINZA)}">{html_esc(e.replace(" (Globo)", ""))}</span>'


def _minutos(h0, h1):
    try:
        a, b = int(h0[:2]) * 60 + int(h0[3:5]), int(h1[:2]) * 60 + int(h1[3:5])
        return (b - a) % 1440 or 120
    except Exception:
        return 120


def _css_futebol():
    st.markdown(f"""<style>
.fu-hero {{position:relative; overflow:hidden; border-radius:18px; padding:20px 24px 18px; margin:6px 0 14px; color:#fff;
    background:repeating-linear-gradient(90deg, #0f5a35 0 64px, #12663c 64px 128px);
    box-shadow:0 10px 30px rgba(0,0,0,{SOMBRA2});}}
.fu-hero::before {{content:""; position:absolute; inset:10px; border:2px solid rgba(255,255,255,.18); border-radius:10px; pointer-events:none;
    background:radial-gradient(circle at 50% 50%, transparent 0 58px, rgba(255,255,255,.18) 58px 60px, transparent 60px),
               linear-gradient(90deg, transparent calc(50% - 1px), rgba(255,255,255,.18) calc(50% - 1px) calc(50% + 1px), transparent calc(50% + 1px));}}
.fu-hero::after {{content:""; position:absolute; inset:0; pointer-events:none;
    background:linear-gradient(105deg, transparent 30%, rgba(255,255,255,.10) 50%, transparent 70%); background-size:220% 100%;
    animation:brilho 9s ease-in-out infinite;}}
.fu-hero .tt {{position:relative; font-size:.72rem; letter-spacing:.12em; text-transform:uppercase; opacity:.85; font-weight:700;}}
.fu-hero .tg {{position:relative; font-size:1.25rem; font-weight:800; margin:2px 0 12px;}}
.fu-hero .placar {{position:relative; display:grid; grid-template-columns:repeat(4, minmax(0, 1fr)); gap:10px;}}
.fu-hero .pc {{background:rgba(0,0,0,.30); border:1px solid rgba(255,255,255,.16); border-radius:12px; padding:10px 14px;
    backdrop-filter:blur(2px); animation:subir .5s cubic-bezier(.2,.7,.2,1) backwards;}}
.fu-hero .pc:nth-child(2) {{animation-delay:.06s;}} .fu-hero .pc:nth-child(3) {{animation-delay:.12s;}} .fu-hero .pc:nth-child(4) {{animation-delay:.18s;}}
.fu-hero .pl {{font-size:.66rem; text-transform:uppercase; letter-spacing:.08em; opacity:.8; font-weight:700;}}
.fu-hero .pv {{font-family:"Roboto Mono", Consolas, monospace; font-size:1.7rem; font-weight:800; line-height:1.15; color:#fff;
    text-shadow:0 0 14px rgba(255,255,255,.25);}}
.fu-hero .ps {{font-size:.72rem; opacity:.85; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;}}
@media (max-width:900px) {{ .fu-hero .placar {{grid-template-columns:repeat(2, minmax(0, 1fr));}} }}
.fu-selo {{flex:none; border-radius:50%; vertical-align:middle; box-shadow:0 0 0 2px {CARTAO}, 0 2px 6px rgba(0,0,0,.25);
    transition:transform .2s;}}
.fu-selo:hover {{transform:scale(1.12);}}
.fu-chip {{display:inline-flex; align-items:center; gap:5px; padding:1px 8px 1px 6px; border-radius:999px; font-size:.72rem; font-weight:600;
    white-space:nowrap; color:{TINTA}; background:color-mix(in srgb, var(--ec) 14%, transparent); border:1px solid color-mix(in srgb, var(--ec) 40%, transparent);}}
.fu-chip::before {{content:""; width:7px; height:7px; border-radius:50%; background:var(--ec);}}
.fu-partida {{background:{CARTAO}; border:1px solid {BORDA}; border-radius:16px; padding:14px 16px 12px; position:relative; overflow:hidden;
    box-shadow:0 6px 20px rgba(0,0,0,{SOMBRA}); animation:subir .5s cubic-bezier(.2,.7,.2,1) backwards;}}
.fu-partida::before {{content:""; position:absolute; left:0; right:0; top:0; height:4px; background:linear-gradient(90deg, var(--ec), color-mix(in srgb, var(--ec) 30%, transparent));}}
.fu-partida .cab {{display:flex; justify-content:space-between; align-items:center; font-size:.66rem; text-transform:uppercase;
    letter-spacing:.1em; color:{CINZA}; font-weight:700; margin-bottom:10px;}}
.fu-partida .jogo {{display:grid; grid-template-columns:1fr auto 1fr; align-items:center; gap:8px; text-align:center;}}
.fu-partida .lado {{display:flex; flex-direction:column; align-items:center; gap:6px; font-weight:700; font-size:.86rem; color:{TINTA};}}
.fu-partida .x {{font-size:.8rem; color:{CINZA}; font-weight:700;}}
.fu-partida .fv {{display:block; text-align:center; font-family:"Roboto Mono", Consolas, monospace; font-size:2.2rem; font-weight:800;
    color:var(--ec); margin:10px 0 2px; line-height:1;}}
.fu-partida .fl {{text-align:center; font-size:.7rem; color:{CINZA}; margin-bottom:10px;}}
.fu-partida .info {{display:flex; flex-wrap:wrap; gap:6px; justify-content:center;}}
.fu-partida .info span.t {{font-size:.72rem; padding:2px 8px; border-radius:999px; background:{CAMPO}; border:1px solid {BORDA}; color:{TINTA2};}}
.fu-tambem {{display:inline-flex; align-items:center; gap:3px; margin-left:6px; padding:0 7px; border-radius:999px; font-size:.68rem;
    font-weight:600; white-space:nowrap; color:{TINTA}; background:color-mix(in srgb, #eda100 18%, transparent);
    border:1px dashed color-mix(in srgb, #eda100 70%, transparent);}}
.fu-tab {{max-height:470px; overflow:auto; border:1px solid {BORDA}; border-radius:12px;}}
.fu-tab table {{width:100%; border-collapse:separate; border-spacing:0; font-size:.78rem;}}
.fu-tab th {{position:sticky; top:0; z-index:1; background:{CAMPO}; color:{CINZA}; font-size:.64rem; text-transform:uppercase;
    letter-spacing:.06em; text-align:left; padding:7px 8px; border-bottom:1px solid {BORDA};}}
.fu-tab td {{padding:6px 8px; border-bottom:1px solid {LINHA}; color:{TINTA}; white-space:nowrap;}}
.fu-tab tr:hover td {{background:{REALCE};}}
.fu-tab .n {{text-align:right; font-variant-numeric:tabular-nums;}}
.fu-tab .pj {{display:flex; align-items:center; gap:6px;}}
.fu-tab .bar {{height:6px; border-radius:3px; background:var(--ec); min-width:2px;}}
.fu-tab .vl {{display:flex; align-items:center; gap:8px; justify-content:flex-end;}}
.fu-ficha {{display:grid; grid-template-columns:auto 1fr; gap:16px; align-items:center; background:{CARTAO}; border:1px solid {BORDA};
    border-radius:16px; padding:14px 18px; margin-bottom:12px; box-shadow:0 6px 20px rgba(0,0,0,{SOMBRA});}}
.fu-ficha .nm {{font-size:1.15rem; font-weight:800; color:{TINTA};}}
.fu-ficha .sub {{font-size:.74rem; color:{CINZA};}}
.fu-ficha .num {{display:flex; flex-wrap:wrap; gap:18px; margin-top:8px;}}
.fu-ficha .num div {{min-width:92px;}}
.fu-ficha .num b {{display:block; font-family:"Roboto Mono", Consolas, monospace; font-size:1.25rem; color:{TINTA};}}
.fu-ficha .num span {{font-size:.66rem; text-transform:uppercase; letter-spacing:.06em; color:{CINZA};}}
.fu-bavi {{border-left:4px solid #c0392b; background:linear-gradient(90deg, color-mix(in srgb, #c0392b 10%, {CARTAO}), {CARTAO} 60%);}}
</style>""", unsafe_allow_html=True)


def _cartao_partida(r, met, titulo):
    suf = "%" if met == "Share" else ""
    a, b = _times(r["partida"])
    cor = COR_FUT.get(r["transmissora"], AZUL)
    jogo = (f'<div class="jogo"><div class="lado">{_selo(a, 46)}<span>{html_esc(_time_fmt(a))}</span></div><div class="x">×</div>'
            f'<div class="lado">{_selo(b, 46)}<span>{html_esc(_time_fmt(b))}</span></div></div>') if b else \
           f'<div class="jogo"><div></div><div class="lado"><span>{html_esc(str(r["partida"]))}</span></div><div></div></div>'
    return (f'<div class="fu-partida" style="--ec:{cor}"><div class="cab"><span>{titulo}</span>{_chip_em(r["transmissora"])}</div>{jogo}'
            f'<span class="fv">{br(r["valor"])}{suf}</span><div class="fl">{tv.SIGLA[met]} · {html_esc(_nome_quadro(r["quadro"]))}</div>'
            f'<div class="info"><span class="t">📅 {_dmy(r["data"])} · {str(r["dia_semana"]).lower()}</span>'
            f'<span class="t">🕒 {r["hora_inicio"]}–{r["hora_fim"] or "?"}</span><span class="t">{rot_mes(r["mes"])}</span>'
            f'{_tambem(r, met)}</div></div>')


def _tabela_classificacao(J, met, emis_cols, limite=400):
    """Todas as transmissões do filtro, da maior para a menor, em estilo de tabela de classificação (com rolagem)."""
    suf = "%" if met == "Share" else ""
    T = J.sort_values("valor", ascending=False).head(limite)
    mx = T["valor"].max() or 1
    mostrar = [e for e in emis_cols if e != "Sem referência"]
    cab = ("<tr><th></th><th>Data</th><th>Hora</th><th>Partida</th><th>Competição</th><th>Transmissora</th><th class='n'>Valor</th>"
           + "".join(f"<th class='n'>{html_esc(e.replace(' (Globo)', '').replace(' (total ligados)', ''))}</th>" for e in mostrar) + "</tr>")
    linhas = []
    for k, (_, r) in enumerate(T.iterrows(), 1):
        a, b = _times(r["partida"])
        pj = (f'<span class="pj">{_partida_selos(r["partida"], 22)}{_tambem(r, met)}</span>' if b
              else html_esc(str(r["partida"])) + _tambem(r, met))
        cor = COR_FUT.get(r["transmissora"], CINZA)
        cels = "".join(f"<td class='n' style='{'font-weight:700; color:' + COR_FUT.get(e, TINTA) if e == r['transmissora'] else 'color:' + TINTA2}'>"
                       f"{br(r[e]) if e in r and pd.notna(r[e]) else '–'}</td>" for e in mostrar)
        linhas.append(f"<tr><td>{_medalha(k)}</td><td>{_dmy(r['data'])} <span style='color:{CINZA}'>{str(r['dia_semana'])[:3].lower()}</span></td>"
                      f"<td>{r['hora_inicio']}</td><td>{pj}</td><td>{CURTO_COMP.get(r['competicao'], '')}</td><td>{_chip_em(r['transmissora'])}</td>"
                      f"<td class='n'><div class='vl'><div class='bar' style='--ec:{cor}; width:{max(4, r['valor'] / mx * 70):.0f}px'></div>"
                      f"<b>{br(r['valor'])}{suf}</b></div></td>{cels}</tr>")
    extra = f"<div class='vs' style='margin-top:4px'>Mostrando as {limite} maiores de {len(J)}. O CSV traz todas.</div>" if len(J) > limite else ""
    st.markdown(f"<div class='fu-tab'><table>{cab}{''.join(linhas)}</table></div>{extra}", unsafe_allow_html=True)


def _ficha_time(busca, J, Jcomp, met):
    """Cartão do time digitado no filtro: jogos, média, mandante × visitante, comparação com a competição e o Ba-Vi."""
    suf, un = ("%", "p.p.") if met == "Share" else ("", "pt")
    alvo = futebol._sa(busca)
    if len(J) == 0:
        return
    nome = None
    for p_ in J["partida"]:
        for t in _times(p_):
            if alvo in futebol._sa(t):
                nome = t
                break
        if nome:
            break
    nome = nome or busca.upper()
    casa = J[J["partida"].map(lambda p_: alvo in futebol._sa(_times(p_)[0]))]
    fora = J[J["partida"].map(lambda p_: alvo in futebol._sa(_times(p_)[1]))]
    media, comp_m = J["valor"].mean(), Jcomp["valor"].mean()
    melhor = J.loc[J["valor"].idxmax()]
    d = media - comp_m
    num = (f'<div><b>{len(J)}</b><span>transmissões</span></div><div><b>{br(media)}{suf}</b><span>média por jogo</span></div>'
           f'<div><b style="color:{SOBE if d >= 0 else DESCE}">{sinal(d)}</b><span>{un} vs média das competições</span></div>'
           f'<div><b>{br(casa["valor"].mean()) if len(casa) else "–"}</b><span>como mandante ({len(casa)})</span></div>'
           f'<div><b>{br(fora["valor"].mean()) if len(fora) else "–"}</b><span>como visitante ({len(fora)})</span></div>')
    st.markdown(f'<div class="fu-ficha">{_selo(nome, 64)}<div><div class="nm">{html_esc(_time_fmt(nome))}</div>'
                f'<div class="sub">melhor jogo: <b>{html_esc(_partida_txt(melhor["partida"]))}</b> · {br(melhor["valor"])}{suf} em '
                f'{_dmy(melhor["data"])} ({html_esc(melhor["transmissora"])})</div><div class="num">{num}</div></div></div>',
                unsafe_allow_html=True)
    if alvo in ("BAHIA", "VITORIA", "VITORIA BA", "BAVI", "BA VI"):
        bv = Jcomp[Jcomp["partida"].map(lambda p_: "BAHIA" in futebol._sa(p_) and "VITORIA" in futebol._sa(p_))]
        if len(bv):
            top = bv.loc[bv["valor"].idxmax()]
            st.markdown(f'<div class="fu-ficha fu-bavi"><div style="display:flex; gap:4px">{_selo("BAHIA", 40)}{_selo("VITORIA BA", 40)}</div>'
                        f'<div><div class="nm">Ba-Vi</div><div class="sub">{len(bv)} clássicos no filtro · média <b>{br(bv["valor"].mean())}{suf}</b> '
                        f'({sinal(bv["valor"].mean() - comp_m)} {un} vs a média) · maior: <b>{html_esc(_partida_txt(top["partida"]))}</b>, '
                        f'{br(top["valor"])}{suf} em {_dmy(top["data"])}</div></div></div>', unsafe_allow_html=True)


def pagina_futebol():
    _css_futebol()
    if identidade_times is None:
        st.warning("O arquivo **identidade_times.py** não está no painel: as bandeiras e as cores dos times aparecem como "
                   "selos simples. Ele deve ficar na raiz do repositório, ao lado do streamlit_app.py.")
    if FUT.empty:
        secao(1, "Futebol", "audiência e share das transmissões de futebol, com a concorrência (mesma base do BI de partidas)")
        msg = _msg_tabela("tv_futebol", _ERRO_FUT) if _ERRO_FUT else "Ainda não há jogos de futebol no painel."
        st.info(msg + " Envie a exportação do Instar Analytics (abas de Rat% e Shr%) ou a planilha modelo em "
                      "**⚙ Atualizar dados → 8 · Futebol**, no rodapé.")
        st.download_button("⬇️ Baixar planilha modelo", futebol.modelo_xlsx(), "modelo_futebol_tv.xlsx", key="fu_modelo_vazio")
        return
    comps_disp = [c for c in futebol.COMPETICOES if c in set(FUT["competicao"])]
    f = st.columns([1.0, 4.0, 1.9, 1.2])
    met = f[0].selectbox("Métrica", ["Audiência", "Share"], key="fu_met", format_func=lambda m: f"{m} ({tv.SIGLA[m]})",
                         help="Como as páginas \"Visão Geral Audiência\" e \"Visão Geral Share\" do BI.")
    comps = f[1].pills("Competição", comps_disp, selection_mode="multi", key="fu_comp", format_func=lambda c: CURTO_COMP.get(c, c),
                       default=[c for c in futebol.PRINCIPAIS if c in comps_disp] or comps_disp[:1])
    suf, un = ("%", "p.p.") if met == "Share" else ("", "pt")
    J0 = futebol.jogos(FUT, met)
    if J0.empty:
        st.info(f"A base de futebol não tem {met.lower()}. Envie a exportação com a aba de {tv.SIGLA[met]}.")
        return
    J0["mes"] = J0["data"].dt.to_period("M").dt.to_timestamp()
    meses = sorted(J0["mes"].unique())
    p0, p1 = f[2].select_slider("Período", options=meses, value=(meses[0], meses[-1]), format_func=rot_mes, key="fu_per")
    if not comps:
        st.warning("Escolha ao menos uma competição.")
        return
    busca = f[3].text_input("Time", key="fu_time", placeholder="ex.: Bahia").strip()
    with st.expander("Mais filtros · quadro, transmissora e emissoras nos gráficos", expanded=False):
        g = st.columns([2.4, 2.2, 2.4])
    quadros_disp = sorted(J0[J0["competicao"].isin(comps)]["quadro"].dropna().unique())
    quadros = g[0].multiselect("Quadro (como no BI)", quadros_disp, key="fu_quadro", placeholder="Todos os quadros das competições",
                               format_func=_nome_quadro)
    trans_disp = [e for e in futebol.EMISSORAS if e in set(J0["transmissora"])]
    trans = g[1].multiselect("Transmissora", trans_disp, default=trans_disp, key="fu_trans", placeholder="Todas")
    linhas_disp = [e for e in futebol.EMISSORAS if (e in trans_disp or e in futebol.AGREGADOS) and not (met == "Share" and e.startswith("TLE"))]
    em_graf = g[2].multiselect("Emissoras nos gráficos", linhas_disp, key="fu_emis",
                               default=[e for e in linhas_disp if e not in futebol.AGREGADOS],
                               help="Como o seletor de emissoras do BI. Transmissoras: média dos jogos que cada uma transmitiu. "
                                    "OCP, sem referência e TLE: média no horário de todos os jogos do filtro.")

    def filtra(J, a, b, com_time=True):
        x = J[J["competicao"].isin(comps) & J["transmissora"].isin(trans or trans_disp) & (J["mes"] >= a) & (J["mes"] <= b)]
        if quadros:
            x = x[x["quadro"].isin(quadros)]
        if busca and com_time:
            x = x[x["partida"].map(lambda p: futebol._sa(busca) in futebol._sa(p))]
        return x

    J = filtra(J0, p0, p1)
    st.session_state["_filtros_fu_txt"] = (f"Futebol · {', '.join(CURTO_COMP.get(c, c) for c in comps)} · {met.lower()} · "
                                           f"{rot_mes(p0)} a {rot_mes(p1)}" + (f" · time: {busca}" if busca else ""))
    if J.empty:
        st.warning("Nenhuma transmissão com esses filtros.")
        return
    JA = filtra(J0, p0 - pd.DateOffset(years=1), p1 - pd.DateOffset(years=1))
    emis_cols = [e for e in futebol.EMISSORAS if e in J.columns and not (met == "Share" and e.startswith("TLE"))]
    top = J.loc[J["valor"].idxmax()]
    por_trans = J.groupby("transmissora")["valor"].agg(["mean", "size"]).reindex([e for e in futebol.EMISSORAS if e in set(J["transmissora"])])
    principal = futebol.TVB if futebol.TVB in por_trans.index else por_trans.index[0]
    m_atual = por_trans.loc[principal, "mean"]
    m_ant = JA[JA["transmissora"] == principal]["valor"].mean() if len(JA) else np.nan

    # ---- placar de abertura
    horas = sum(_minutos(a, b) for a, b in zip(J["hora_inicio"], J["hora_fim"].fillna(""))) / 60
    a_, b_ = _times(top["partida"])
    st.markdown(
        f'<div class="fu-hero"><div class="tt">⚽ Futebol na TV · {html_esc(" · ".join(CURTO_COMP.get(c, c) for c in comps))}</div>'
        f'<div class="tg">{rot_mes(p0)} a {rot_mes(p1)}{" · " + html_esc(busca.title()) if busca else ""}</div><div class="placar">'
        f'<div class="pc"><div class="pl">Transmissões</div><div class="pv">{len(J)}</div><div class="ps">{len(por_trans)} emissoras</div></div>'
        f'<div class="pc"><div class="pl">Média por jogo · {html_esc(principal.replace(" (Globo)", ""))}</div><div class="pv">{br(m_atual)}</div>'
        f'<div class="ps">{tv.SIGLA[met]}' + (f' · {sinal(m_atual - m_ant)} {un} vs ano anterior' if pd.notna(m_ant) else "") + '</div></div>'
        f'<div class="pc"><div class="pl">Maior {met.lower()}</div><div class="pv">{br(top["valor"])}</div>'
        f'<div class="ps">{html_esc(_time_fmt(a_))}{" × " + html_esc(_time_fmt(b_)) if b_ else ""}</div></div>'
        f'<div class="pc"><div class="pl">Horas de futebol no ar</div><div class="pv">{br(horas, 0)}</div>'
        f'<div class="ps">≈ {br(horas / max(len(J), 1) * 60, 0)} min por transmissão</div></div></div></div>', unsafe_allow_html=True)
    if busca:
        _ficha_time(busca, J, filtra(J0, p0, p1, com_time=False), met)

    # ---- 1. visão geral (páginas "Visão Geral Audiência / Share" do BI)
    secao(1, f"Visão geral · {met.lower()}", f"{len(J)} transmissões · média por emissora e o jogo Top 1")
    c1, c2 = st.columns([2.35, 1])
    with c1:
        for chave, tit, kk in (("ano", "por ano", "fu_ano"), ("mes", "por mês", "fu_mes")):
            with cartao(f"{met} média {tit}", f"{tv.SIGLA[met]} · transmissoras: média dos jogos que transmitiram"):
                fig = go.Figure()
                base_ = J.assign(ano=J["data"].dt.year)
                # eixo com TODOS os meses (ou anos) do período, em ordem; quem não transmitiu num mês fica vazio ali
                eixo = (list(range(int(base_["ano"].min()), int(base_["ano"].max()) + 1)) if chave == "ano"
                        else list(pd.date_range(J["mes"].min(), J["mes"].max(), freq="MS")))
                rot_x = [str(a) for a in eixo] if chave == "ano" else [rot_mes(m) for m in eixo]
                for e, s in _media_por(base_, chave, em_graf or linhas_disp).items():
                    s = s.reindex(eixo)
                    x = rot_x
                    fig.add_scatter(x=x, y=s.values, name=e.replace(" (total ligados)", ""), mode="lines+markers", connectgaps=False,
                                    line=dict(color=COR_FUT.get(e, CINZA), width=3 if e == futebol.TVB else 2,
                                              dash="dot" if e in futebol.AGREGADOS else "solid", shape="spline", smoothing=.6),
                                    marker=dict(size=7 if chave == "ano" else 5),
                                    hovertemplate=f"<b>{e}</b> · %{{x}}: %{{y:.2f}}{suf}<extra></extra>")
                layout(fig, 250, legenda=True)
                fig.update_xaxes(tickangle=-45 if chave == "mes" else 0, tickfont=dict(size=10), type="category",
                                 categoryorder="array", categoryarray=rot_x)
                st.plotly_chart(fig, config=CFG, key=kk)
    with c2:
        st.markdown(_cartao_partida(top, met, f"Top 1 · {met.lower()}"), unsafe_allow_html=True)
        seg = J.drop(index=top.name).nlargest(4, "valor")
        st.markdown('<div class="vs" style="margin:12px 0 6px"><b>NA SEQUÊNCIA</b></div>' + "".join(
            f'<div style="display:flex; align-items:center; gap:8px; padding:6px 2px; border-bottom:1px solid {LINHA}; font-size:.8rem">'
            f'{_medalha(k)}<span style="flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; display:flex; '
            f'align-items:center; gap:5px">{_partida_selos(r["partida"], 18)}</span><b>{br(r["valor"])}{suf}</b></div>'
            for k, (_, r) in enumerate(seg.iterrows(), 2)),
            unsafe_allow_html=True)
    frases = [f"A transmissão de maior {met.lower()} foi <b>{html_esc(_partida_txt(top['partida']))}</b>, em {_dmy(top['data'])}, com "
              f"<b>{br(top['valor'])}{suf}</b> na {html_esc(top['transmissora'])}."]
    if len(por_trans) > 1:
        dif = por_trans["mean"].sort_values(ascending=False)
        frases.append(f"Na média, os jogos da <b>{dif.index[0]}</b> marcaram <b>{br(dif.iloc[0])}{suf}</b>, "
                      f"{br(dif.iloc[0] - dif.iloc[1])} {un} acima dos da {dif.index[1]} ({br(dif.iloc[1])}{suf}).")
    if pd.notna(m_ant):
        d_ = m_atual - m_ant
        frases.append(f"A média por jogo da {principal} {'subiu' if d_ > 0 else 'caiu'}: {'alta' if d_ > 0 else 'queda'} de "
                      f"{br(abs(d_))} {un} vs o mesmo período do ano anterior.")
    if J["competicao"].nunique() > 1:
        pc = J[J["transmissora"] == principal].groupby("competicao")["valor"].mean().sort_values(ascending=False)
        if len(pc) > 1:
            frases.append(f"Na {principal}, por competição: " + "; ".join(f"<b>{CURTO_COMP.get(c, c)}</b> {br(v)}{suf}" for c, v in pc.items()) + ".")
    with cartao("Resumo", f"{len(J)} transmissões · {met.lower()}"):
        st.markdown('<ul class="resumo">' + "".join(
            f'<li><span class="ic {_icone_resumo(f_)[1]}">{_icone_resumo(f_)[0]}</span><span>{f_}</span></li>' for f_ in frases)
            + "</ul>", unsafe_allow_html=True)

    # ---- 2. linha do tempo
    secao(2, "Linha do tempo das transmissões", "cada ponto é uma transmissão · tamanho = valor · os picos ganham o nome do jogo")
    with cartao(f"{met} de cada transmissão", f"{tv.SIGLA[met]} da emissora que transmitiu · passe o mouse para ver o jogo"):
        fig = go.Figure()
        vmax = J["valor"].max() or 1
        for e in [x for x in futebol.EMISSORAS if x in set(J["transmissora"])]:
            x = J[J["transmissora"] == e]
            fig.add_scatter(x=x["data"], y=x["valor"], mode="markers", name=e, cliponaxis=False,     # pontos sempre visíveis
                            marker=dict(size=6 + 18 * np.sqrt(x["valor"].clip(lower=0) / vmax), color=COR_FUT.get(e, CINZA),
                                        opacity=.78, line=dict(width=1, color=CARTAO)),
                            customdata=np.stack([x["partida"].map(_partida_txt), x["hora_inicio"], x["competicao"].map(lambda c: CURTO_COMP.get(c, c))], axis=-1),
                            hovertemplate="<b>%{customdata[0]}</b><br>%{x|%d/%m/%Y} · %{customdata[1]} · %{customdata[2]}<br>"
                                          f"{e}: %{{y:.2f}}{suf}<extra></extra>")
        picos = []                                              # até 3 picos, afastados no tempo (sem rótulos encavalados)
        for _, r in J.sort_values("valor", ascending=False).iterrows():
            if all(abs((r["data"] - q["data"]).days) > 75 for q in picos):
                picos.append(r)
            if len(picos) == 3:
                break
        for k, r in enumerate(picos):
            a_p, b_p = _times(r["partida"])
            fig.add_annotation(x=r["data"], y=r["valor"], text=f"{_time_fmt(a_p)} × {_time_fmt(b_p)}" if b_p else _time_fmt(a_p),
                               showarrow=True, arrowhead=0, ax=0, ay=-24 - 14 * k, font=dict(size=10, color=TINTA2),
                               arrowcolor=CINZA_CLARO, bgcolor=CARTAO, borderpad=2)
        layout(fig, 360, legenda=True)
        ini_t, fim_t = J["data"].min(), J["data"].max()
        marcas = [m for m in pd.date_range(ini_t.to_period("M").to_timestamp(), fim_t, freq="MS")
                  if m.month in ((1, 7) if (fim_t - ini_t).days > 540 else (1, 4, 7, 10))]
        fig.update_xaxes(tickvals=marcas, ticktext=[rot_mes(m) for m in marcas])                # datas em português
        st.plotly_chart(fig, config=CFG, key="fu_linha_tempo")

    # ---- 3. visão por emissora (página "Visão Geral Emissora" do BI)
    secao(3, "Visão por emissora", "média por jogo e quantidade de transmissões de cada emissora")
    serie_m = J[J["transmissora"] == principal].groupby("mes")["valor"].mean()
    camp = J.groupby("quadro")["valor"].agg(["mean", "size"])
    camp = camp[camp["size"] >= 3] if (camp["size"] >= 3).any() else camp
    por_hora = J.assign(h=J["hora_inicio"].str[:2] + "h").groupby("h")["valor"].agg(["mean", "size"])
    por_hora = por_hora[por_hora["size"] >= 3] if (por_hora["size"] >= 3).any() else por_hora
    por_mes = J.groupby("mes")["valor"].mean()
    kpis([(f"Média por jogo · {principal}", f"{br(m_atual)}{suf}",
           (_dpt(m_atual, m_ant).replace(" pt", f" {un}") + " vs mesmo período do ano anterior") if pd.notna(m_ant)
           else f"{int(por_trans.loc[principal, 'size'])} transmissões", COR_FUT.get(principal, AZUL), serie_m.tolist()[-13:]),
          ("Transmissões", f"{len(J)}", " ".join(_chip_em(e) + f" <b>{int(n)}</b>" for e, n in por_trans["size"].items()), AZUL),
          ("Melhor campeonato", f'<span style="font-size:1.05rem">{html_esc(_nome_quadro(camp["mean"].idxmax()))}</span>',
           f"média {br(camp['mean'].max())}{suf} · {int(camp.loc[camp['mean'].idxmax(), 'size'])} transmissões", VERDE),
          ("Melhor horário e mês", f"{por_hora['mean'].idxmax()}", f"média {br(por_hora['mean'].max())}{suf} · melhor mês: <b>{rot_mes(por_mes.idxmax())}</b>", AMARELO)])
    c1, c2 = st.columns([1, 1.35])
    with c1, cartao("Média e transmissões por emissora", f"colunas: {tv.SIGLA[met]} médio por jogo · linha: número de transmissões"):
        fig = go.Figure()
        fig.add_bar(x=[e.replace(" (Globo)", "") for e in por_trans.index], y=por_trans["mean"].values, name=f"média ({tv.SIGLA[met]})",
                    marker_color=[COR_FUT.get(e, CINZA) for e in por_trans.index], text=[br(v) for v in por_trans["mean"]],
                    textposition="inside", insidetextanchor="middle", textfont=dict(size=12, color="#ffffff"),
                    hovertemplate="%{x}: %{y:.2f}" + suf + "<extra></extra>")
        fig.add_scatter(x=[e.replace(" (Globo)", "") for e in por_trans.index], y=por_trans["size"].values, name="transmissões", yaxis="y2",
                        mode="lines+markers", line=dict(color=TINTA2, width=2), marker=dict(size=8, symbol="diamond"),
                        hovertemplate="%{x}: %{y} transmissões<extra></extra>")
        layout(fig, 320, legenda=True)
        fig.update_layout(yaxis2=dict(overlaying="y", side="right", showgrid=False, tickfont=dict(size=10), rangemode="tozero",
                                      automargin=True, tickformat=",.0f"), margin=dict(r=40))
        st.plotly_chart(fig, config=CFG, key="fu_combo")
    longo = J["mes"].nunique() > 18
    with c2, cartao(f"{met} média por {'trimestre' if longo else 'mês'} e emissora", f"{tv.SIGLA[met]} da transmissora · colunas agrupadas"):
        Jt = J.assign(t=J["data"].dt.to_period("Q").dt.to_timestamp() if longo else J["mes"])
        piv = Jt.pivot_table(index="t", columns="transmissora", values="valor", aggfunc="mean")
        piv = piv.reindex(pd.date_range(piv.index.min(), piv.index.max(), freq="QS" if longo else "MS"))   # todos os períodos, em ordem
        rot_t = (lambda m: f"{(m.month - 1) // 3 + 1}T{str(m.year)[2:]}") if longo else rot_mes
        fig = go.Figure()
        for e in [x for x in futebol.EMISSORAS if x in piv.columns]:
            fig.add_bar(x=[rot_t(m) for m in piv.index], y=piv[e].values, name=e, marker_color=COR_FUT.get(e, CINZA),
                        hovertemplate=f"<b>{e}</b> · %{{x}}: %{{y:.2f}}{suf}<extra></extra>")
        layout(fig, 320, legenda=True).update_layout(barmode="group", bargap=.2, bargroupgap=.05)
        fig.update_xaxes(tickangle=-45 if len(piv) > 8 else 0, tickfont=dict(size=10), type="category",
                         categoryorder="array", categoryarray=[rot_t(m) for m in piv.index])
        st.plotly_chart(fig, config=CFG, key="fu_mes_emis")

    # ---- 4. partidas (as tabelas do BI, em estilo de classificação)
    secao(4, "Partidas", "todas as transmissões do filtro, da maior para a menor, com o que cada emissora marcou no mesmo horário")
    abas_t = st.tabs([f"🏆 {m_}" for m_ in ("Audiência", "Share")])
    for aba_t, m_ in zip(abas_t, ("Audiência", "Share")):
        with aba_t:
            Jm = futebol.jogos(FUT, m_)
            if Jm.empty:
                st.info(f"Sem {m_.lower()} na base.")
                continue
            Jm["mes"] = Jm["data"].dt.to_period("M").dt.to_timestamp()
            Jm = filtra(Jm, p0, p1)
            _tabela_classificacao(Jm, m_, [e for e in futebol.EMISSORAS if e in Jm.columns and not (m_ == "Share" and e.startswith("TLE"))])
    exp = J[["data", "dia_semana", "hora_inicio", "partida", "quadro", "competicao", "transmissora", "valor"] + emis_cols].copy()
    exp["data"] = exp["data"].dt.strftime("%d/%m/%Y")
    st.download_button(f"⬇️ Baixar as {len(exp)} transmissões do filtro ({met.lower()}, CSV)",
                       exp.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"), f"futebol_{met.lower()}_{p0:%Y%m}_{p1:%Y%m}.csv",
                       key="fu_csv")

    # ---- 5. concorrência durante os jogos
    secao(5, "Concorrência durante os jogos", "média de cada emissora no horário dos jogos e vantagem da transmissora")
    c1, c2 = st.columns([1.3, 1])
    tle_m = J["TLE (total ligados)"].mean() if "TLE (total ligados)" in J.columns and met == "Audiência" else None
    with c1, cartao(f"{met} de cada emissora", f"{tv.SIGLA[met]} médio no horário dos jogos de cada transmissora"
                    + (f" · TVs ligadas (TLE): {br(tle_m)}" if tle_m is not None and pd.notna(tle_m) else "")):
        grupos = [x for x in futebol.EMISSORAS if x in set(J["transmissora"])]
        fig = go.Figure()
        for e in [x for x in emis_cols if x not in ("Sem referência", "TLE (total ligados)")]:
            fig.add_bar(x=[f"Jogos na {g_.replace(' (Globo)', '')}" for g_ in grupos], y=[J[J["transmissora"] == g_][e].mean() for g_ in grupos],
                        name=e, marker_color=COR_FUT.get(e, CINZA), hovertemplate=f"<b>{e}</b> · %{{x}}: %{{y:.2f}}{suf}<extra></extra>")
        layout(fig, 320, legenda=True).update_layout(barmode="group", bargap=.25, bargroupgap=.06)
        st.plotly_chart(fig, config=CFG, key="fu_conc")
    with c2, cartao("Vantagem da transmissora", f"transmissora − 2ª emissora mais vista no mesmo horário · {un}"):
        rivais_cols = [e for e in emis_cols if e not in futebol.AGREGADOS]
        van = []
        for _, r in J.iterrows():
            outros = [r[e] for e in rivais_cols if e != r["transmissora"] and pd.notna(r.get(e))]
            if outros and pd.notna(r["valor"]):
                van.append((r["transmissora"], r["competicao"], r["valor"] - max(outros)))
        V = pd.DataFrame(van, columns=["t", "c", "v"])
        fig = go.Figure()
        if len(V):
            gm = V.groupby(["t", "c"])["v"].mean().reset_index()
            cores_c = {futebol.SERIE_A: AZUL, futebol.SELECAO: VERDE, futebol.SELECAO_F: "#e87ba4", futebol.COPA: "#00a3a3",
                       futebol.OUTROS: "#9aa3b5", futebol.PRE_POS: "#c7ccd6"}
            for c in [x for x in futebol.COMPETICOES if x in set(gm["c"])]:
                gc = gm[gm["c"] == c]
                fig.add_bar(x=[t.replace(" (Globo)", "") for t in gc["t"]], y=gc["v"], name=CURTO_COMP.get(c, c),
                            text=[sinal(v, 1) for v in gc["v"]], textposition="outside", textfont=dict(size=10), cliponaxis=False,
                            marker_color=cores_c.get(c, CINZA), hovertemplate=f"<b>{CURTO_COMP.get(c, c)}</b> · %{{x}}: %{{y:+.2f}} {un}<extra></extra>")
        layout(fig, 320, legenda=True).update_layout(barmode="group", bargap=.3)
        st.plotly_chart(fig, config=CFG, key="fu_vant")

    sim = J[J["simultanea"].map(lambda x: isinstance(x, list) and len(x) > 0)] if "simultanea" in J.columns else J.iloc[0:0]
    if len(sim):
        jogos_sim = sim.drop_duplicates(["data", "hora_inicio", "partida"]).sort_values("data", ascending=False).head(14)
        with cartao("Mesmo jogo, mais de uma emissora",
                    f"{sim.drop_duplicates(['data', 'hora_inicio', 'partida']).shape[0]} partidas transmitidas ao mesmo tempo por duas "
                    f"emissoras · {tv.SIGLA[met]} de cada transmissão · as mais recentes"):
            fig = go.Figure()
            rot = [f"{_partida_txt(r['partida'])} · {_dmy(r['data'])}" for _, r in jogos_sim.iterrows()]
            emis_sim = [e for e in futebol.EMISSORAS if e in set(sim["transmissora"])]
            for e in emis_sim:
                vals = []
                for _, r in jogos_sim.iterrows():
                    linha = sim[(sim["data"] == r["data"]) & (sim["hora_inicio"] == r["hora_inicio"]) & (sim["partida"] == r["partida"]) &
                                (sim["transmissora"] == e)]
                    vals.append(linha["valor"].iloc[0] if len(linha) else None)
                fig.add_bar(y=rot, x=vals, orientation="h", name=e, marker_color=COR_FUT.get(e, CINZA),
                            text=[br(v) if v is not None else "" for v in vals], textposition="outside", textfont=dict(size=10),
                            cliponaxis=False, hovertemplate=f"<b>{e}</b> · %{{y}}: %{{x:.2f}}{suf}<extra></extra>")
            layout(fig, 60 + 34 * len(jogos_sim), legenda=True).update_layout(barmode="group", bargap=.25, bargroupgap=.05)
            fig.update_yaxes(autorange="reversed", tickformat="", tickfont=dict(size=10))
            st.plotly_chart(fig, config=CFG, key="fu_simult")

    # ---- 6. quando o futebol rende mais
    secao(6, "Quando o futebol rende mais", f"{met.lower()} médio por dia da semana e horário de início · número de transmissões em cada célula")
    base_ = J.assign(h=J["hora_inicio"].str[:2] + "h")
    horas_x = sorted(base_["h"].unique())
    dias_y = [d for d in futebol.DIAS if d in set(base_["dia_semana"])]
    z = base_.pivot_table(index="dia_semana", columns="h", values="valor", aggfunc="mean").reindex(index=dias_y, columns=horas_x)
    n = base_.pivot_table(index="dia_semana", columns="h", values="valor", aggfunc="size").reindex(index=dias_y, columns=horas_x)
    with cartao("Dia da semana × horário de início", f"cor = {tv.SIGLA[met]} médio por transmissão · células vazias: sem jogo"):
        txt = [[(f"{br(v)}<br><span style='font-size:9px'>{int(k)} jogo{'s' if k != 1 else ''}</span>" if pd.notna(v) else "")
                for v, k in zip(zr, nr)] for zr, nr in zip(z.values, n.fillna(0).values)]
        fig = go.Figure(go.Heatmap(z=z.values, x=horas_x, y=dias_y, colorscale=SEQ, text=txt, texttemplate="%{text}",
                                   textfont=dict(size=10), xgap=3, ygap=3, showscale=False, hoverongaps=False,
                                   hovertemplate="%{y} · %{x}: %{z:.2f}" + suf + "<extra></extra>"))
        layout(fig, 60 + 46 * len(dias_y))
        fig.update_yaxes(autorange="reversed", tickformat="", gridcolor="rgba(0,0,0,0)")
        fig.update_xaxes(side="top", gridcolor="rgba(0,0,0,0)")
        st.plotly_chart(fig, config=CFG, key="fu_calor")
    st.markdown('<div class="rodape">Fonte: Kantar IBOPE (Instar Analytics), "Competição de Faixas Horárias" · Total Domicílios · '
                'Grande Salvador · Live, a mesma base do BI "Relatório Partidas Futebol". Valor da transmissão = o da emissora que '
                'transmitiu; as demais colunas mostram cada emissora no mesmo horário. OCP, "sem referência" e TLE (total de TVs '
                'ligadas) são agregados e ficam fora da vantagem. Jogos transmitidos por duas emissoras aparecem uma vez por emissora. '
                'Os selos com as iniciais substituem os escudos, que são marcas dos clubes.</div>', unsafe_allow_html=True)


with paginas[ABAS.index("Futebol")], _remonta("Futebol"):
    st.session_state["_aba_atual"] = "Futebol"
    if _calcula("Futebol"):
        _aba_segura("Futebol", pagina_futebol, indice=True)

# =================================================================================== JORNALISMO · MINUTO A MINUTO · DEMOGRÁFICO
_DIA_SEM = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def _b1(v):
    return br(v, 1)


def _s1(v):
    return sinal(v, 1)


def _fmt1(df, cols):
    df = df.copy()
    for c_ in cols:
        df[c_] = [_b1(v) if pd.notna(v) else "–" for v in df[c_]]
    return df
COR_AGREG = {"NI Conteúdo": "#8c564b", "OCA": "#eda100", "Canais Pagos": "#00a3a3", "NI Falha": "#b9a7e8"}


def _jor_dados():
    """Dados de jornalismo da sessão: os arquivos enviados (ficam só na sessão de quem enviou) ou, na demonstração,
    os fictícios. Devolve (dados, origem, chave para o cache)."""
    env = st.session_state.get("jor_enviado")
    if env:
        return env, "enviado", f"env{st.session_state.get('jor_versao', 0)}"
    if MODO_DEMO and JOR is not None:
        return _jor_ficticio(), "fictício", "fic"
    return {}, "", "vazio"


@st.cache_data(show_spinner="Gerando os dados fictícios de jornalismo…")
def _jor_ficticio():
    return JOR.ficticio()


@st.cache_data(show_spinner=False, max_entries=6)
def _jor_media_dia(chave, _D):
    return JOR.media_dia(_D["MIN"])


@st.cache_data(show_spinner=False, max_entries=12)
def _jor_categorias(chave, programa, datas, _D):
    return JOR.por_categoria(_D["MIN"], _D.get("NOAR"), _D.get("QUAL"), programa, list(datas))


def _cor_emis(e, rivais):
    if e == JOR.TVB:
        return AZUL
    if e == JOR.TLE:
        return TINTA
    if e in COR_AGREG:
        return COR_AGREG[e]
    return CORES_CONC[rivais.index(e) % len(CORES_CONC)] if e in rivais else CINZA


def _rivais(MD, programa):
    x = MD[(MD["programa"] == programa) & ~MD["emissora"].isin([JOR.TVB] + JOR.AGREGADOS)]
    return list(x.groupby("emissora", observed=True)["aud"].mean().sort_values(ascending=False).index.astype(str))


def _rot_dia(d):
    d = pd.Timestamp(d)
    return f"{_DIA_SEM[d.dayofweek]} {d:%d/%m}"


def _virgula(txt):
    """Números das frases do módulo (12.5) no padrão brasileiro (12,5); horários (06:28) ficam como estão."""
    return re.sub(r"(?<=\d)\.(?=\d)", ",", txt)


def _hm_dt(m):
    return pd.to_datetime("2000-01-01 " + pd.Series(m).astype(str))


def _sem_dados_jor():
    st.info("Ainda não há dados de jornalismo no painel. Envie os arquivos do minuto a minuto (consolidado ou prévia) e a "
            "qualificação de conteúdo em **⚙ Atualizar dados → 9 · Programas e minuto a minuto**, no rodapé.")


def _selo_jor(origem, tipos):
    partes = []
    if origem == "fictício":
        partes.append("números, matérias e concorrentes <b>fictícios</b> (demonstração)")
    elif origem == "enviado":
        partes.append("arquivos enviados <b>nesta sessão</b> (somem ao fechar o navegador; na versão definitiva ficam no banco)")
    if "prévia" in set(tipos):
        partes.append("tem dia em <b>prévia</b>: o consolidado costuma vir alguns pontos acima no share e substitui a prévia ao chegar")
    if partes:
        st.markdown('<div class="vs" style="margin:-2px 0 8px">ⓘ ' + " · ".join(partes) + "</div>", unsafe_allow_html=True)


def _escolhe_programa(D, chave):
    progs = [p for p in JOR.GRADE_DEMO if p in set(D["MIN"]["programa"].astype(str))] or sorted(set(D["MIN"]["programa"].astype(str)))
    if st.session_state.get(chave) not in progs:
        st.session_state.pop(chave, None)
    return st.segmented_control("Programa", progs, default=progs[0], key=chave, label_visibility="collapsed") or progs[0]


def pagina_jornalismo():
    if JOR is None:
        st.warning("O arquivo **jornalismo_tv.py** não está no painel: suba-o junto do streamlit_app.py.")
        return
    D, origem, chave = _jor_dados()
    if not D or D.get("MIN") is None or not len(D["MIN"]):
        _sem_dados_jor()
        return
    MD = _jor_media_dia(chave, D)
    c = st.columns([2.2, 1.4, 2.4])
    with c[0]:
        prog = _escolhe_programa(D, "jor_prog")
    md = MD[MD["programa"] == prog]
    dias = sorted(pd.to_datetime(md["data"].unique()))
    semanas = sorted({d - pd.Timedelta(days=d.dayofweek) for d in dias}, reverse=True)
    # abre na semana mais recente com pelo menos 3 dias consolidados (a atual pode ter só a prévia de hoje)
    cons = sorted(pd.to_datetime(md.loc[md["tipo"].astype(str) == "consolidado", "data"].unique()))
    s0 = next((s_ for s_ in semanas if sum(s_ <= d < s_ + pd.Timedelta(days=7) for d in cons) >= 3), semanas[0])
    lim_ini, lim_fim = dias[0].date(), dias[-1].date()
    padrao_per = (max(s0.date(), lim_ini), min((s0 + pd.Timedelta(days=6)).date(), lim_fim))
    v = st.session_state.get("jor_per")
    if not v or not all(lim_ini <= x <= lim_fim for x in v):    # outro programa / dados novos: volta para a semana padrão
        st.session_state["jor_per"] = padrao_per
    with c[1]:
        per_sel = st.date_input("Período", min_value=lim_ini, max_value=lim_fim, format="DD/MM/YYYY", key="jor_per",
                                label_visibility="collapsed", help="Clique no primeiro e no último dia do período")
    per_sel = tuple(per_sel) if isinstance(per_sel, (tuple, list)) else (per_sel,)
    ini_p = pd.Timestamp(per_sel[0]) if per_sel else s0
    fim_p = pd.Timestamp(per_sel[-1]) if per_sel else s0 + pd.Timedelta(days=6)
    sem = ini_p                                                         # início do período escolhido
    n_dias = (fim_p - ini_p).days + 1
    eh_semana = n_dias == 7 and ini_p.dayofweek == 0
    rot_per = f"{ini_p:%d/%m} a {fim_p:%d/%m/%Y}" if n_dias > 1 else f"{ini_p:%d/%m/%Y}"
    rot_ant_ = "semana anterior" if eh_semana else "período anterior"
    nome_per = "semana" if eh_semana else "período"
    partes = ["Semana", "Matérias", "Desempenho"]
    with c[2]:
        parte = st.segmented_control("Parte", partes, default=partes[0], key="jor_parte", label_visibility="collapsed") or partes[0]
    ver = lambda n: TODAS_AS_ABAS or parte == n                     # noqa: E731
    dias_sem = [d for d in dias if ini_p <= d <= fim_p]
    if not dias_sem:
        st.info("Não há dados do programa nesse período. Escolha outras datas no calendário.")
        return
    _selo_jor(origem, md[md["data"].isin(dias_sem)]["tipo"].astype(str))
    rivais = _rivais(MD, prog)
    rival = rivais[0] if rivais else None
    tvb = md[md["emissora"] == JOR.TVB].set_index("data")

    if ver("Semana"):
        secao(1, "A semana" if eh_semana else "O período", f"{prog} · {rot_per} · média dos minutos do programa em cada dia")
        ws = md[md["data"].isin(dias_sem)]
        ant = [d for d in dias if ini_p - pd.Timedelta(days=n_dias) <= d < ini_p]      # mesmo número de dias, logo antes
        w_tv, a_tv = tvb.loc[tvb.index.isin(dias_sem)], tvb.loc[tvb.index.isin(ant)]
        def _med(df, e, col, ds):
            x = df[(df["emissora"] == e) & df["data"].isin(ds)][col]
            return x.mean() if len(x) else np.nan
        vant = w_tv["aud"].mean() - _med(md, rival, "aud", dias_sem) if rival else np.nan
        melhor = w_tv["aud"].idxmax() if len(w_tv) else None
        kpis([("Audiência média", _b1(w_tv["aud"].mean()), f"{rot_ant_}: {_b1(a_tv['aud'].mean())}" if len(a_tv) else "–", AZUL,
               tvb["aud"].tail(30).values),
              ("Share médio", f"{_b1(w_tv['shr'].mean())}%", f"{rot_ant_}: {_b1(a_tv['shr'].mean())}%" if len(a_tv) else "–", LARANJA,
               tvb["shr"].tail(30).values),
              (f"Vantagem sobre a {rival or '2ª'}", f"{_b1(vant)} pt", f"{rival}: {_b1(_med(md, rival, 'aud', dias_sem))} de audiência",
               VERDE if (vant or 0) > 0 else VERMELHO),
              ("Melhor dia", _rot_dia(melhor) if melhor is not None else "–",
               f"{_b1(w_tv['aud'].max())} de audiência" if len(w_tv) else "", "#7b5cff")])
        ems = [JOR.TVB] + rivais[:3] + ["NI Conteúdo", JOR.TLE]
        for met, col, chv in (("Audiência (%)", "aud", "jor_sem_aud"), ("Share (%)", "shr", "jor_sem_shr")):
            barras = len(dias_sem) <= 10
            with cartao(f"{met} por emissora", f"{prog} · " + ("cada grupo é um dia" if barras else "um ponto por dia")):
                fig = go.Figure()
                for e in [x for x in ems if x in set(ws["emissora"].astype(str))]:
                    if col == "shr" and e == JOR.TLE:
                        continue
                    z = ws[ws["emissora"] == e].sort_values("data")
                    if barras:
                        fig.add_bar(x=[_rot_dia(d) for d in z["data"]], y=z[col], name=e, marker_color=_cor_emis(e, rivais),
                                    text=[_b1(v) for v in z[col]], textposition="outside", textfont=dict(size=10),
                                    hovertemplate=f"<b>{e}</b> · %{{x}}: %{{y:.1f}}<extra></extra>")
                    else:
                        fig.add_scatter(x=z["data"], y=z[col], name=e, mode="lines+markers" if len(z) <= 45 else "lines",
                                        line=dict(color=_cor_emis(e, rivais), width=2.4 if e == JOR.TVB else 1.6),
                                        marker=dict(size=4), hovertemplate=f"<b>{e}</b> · %{{x|%a %d/%m/%Y}}: %{{y:.1f}}<extra></extra>")
                layout(fig, 300, legenda=True).update_layout(barmode="group", bargap=.22, bargroupgap=.06)
                if not barras:
                    fig.update_xaxes(tickformat="%d/%m")
                st.plotly_chart(fig, config=CFG, key=chv)
        # destaques
        fr = []
        if len(w_tv) and len(a_tv):
            dd = w_tv["aud"].mean() - a_tv["aud"].mean()
            fr.append(f"Audiência média {'acima' if dd >= 0 else 'abaixo'} {'da semana anterior' if eh_semana else 'do período anterior'}: <b>{_s1(dd)}</b> pt "
                      f"({_b1(a_tv['aud'].mean())} → {_b1(w_tv['aud'].mean())}).")
        if len(w_tv):
            hist = tvb[tvb.index < w_tv["shr"].idxmax()]["shr"]
            mx = w_tv["shr"].max()
            maiores = hist[hist >= mx]
            fr.append(f"Maior share {'da semana' if eh_semana else 'do período'}: <b>{_b1(mx)}%</b> em {_rot_dia(w_tv['shr'].idxmax())}"
                      + (f", o maior desde {pd.Timestamp(maiores.index.max()):%d/%m/%Y}." if len(maiores) else ", o maior de todo o histórico no painel."))
        if rival:
            r_w, r_a = _med(md, rival, "aud", dias_sem), _med(md, rival, "aud", ant)
            if pd.notna(r_w) and pd.notna(r_a):
                fr.append(f"{rival}: {_b1(r_a)} → {_b1(r_w)} de audiência média ({_s1(r_w - r_a)} pt).")
        if fr:
            with cartao(f"Destaques {'da semana' if eh_semana else 'do período'}", "frases geradas pelo painel a partir dos números acima"):
                st.markdown('<ul class="resumo">' + "".join(f"<li><span>{f_}</span></li>" for f_ in fr) + "</ul>", unsafe_allow_html=True)

    if ver("Matérias"):
        secao(2, "Matérias", "audiência de cada matéria, o que a concorrência exibia e que tipo de matéria segura o público")
        if D.get("NOAR") is None or not len(D["NOAR"]):
            st.info("Os arquivos enviados não trazem o que estava no ar (só a prévia tem esse formato).")
        else:
            dias_m = [d for d in dias_sem if ((D["NOAR"]["data"] == d) & (D["NOAR"]["programa"] == prog)).any()] or dias_sem
            if st.session_state.get("jor_dia") not in dias_m:
                st.session_state.pop("jor_dia", None)
            if len(dias_m) <= 7:
                dia = st.segmented_control("Dia", dias_m, default=dias_m[-1], format_func=_rot_dia, key="jor_dia",
                                           label_visibility="collapsed") or dias_m[-1]
            else:
                dia = st.selectbox("Dia", dias_m[::-1], format_func=lambda d: f"{_DIA_SEM[d.dayofweek]} {d:%d/%m/%Y}",
                                   key="jor_dia_lista", label_visibility="collapsed")
            mt = JOR.materias(D["MIN"], D["NOAR"], D.get("QUAL"), dia, prog)
            if mt.empty:
                st.info("Sem matérias registradas nesse dia.")
            else:
                so = mt[mt["item"] == "matéria"]
                itv = JOR.intervalos(D["MIN"], D["NOAR"], dia, prog)
                melhor = so.loc[so["ganho"].idxmax()] if len(so) else None
                pior = so.loc[so["ganho"].idxmin()] if len(so) else None
                kpis([("Matérias", str(len(so)), f"{int(so['minutos'].sum())} minutos no ar", AZUL),
                      ("Mais ganhou público", f"{_s1(melhor['ganho'])} pt" if melhor is not None else "–",
                       html_esc(str(melhor["titulo"]).capitalize()[:70]) if melhor is not None else "", VERDE),
                      ("Mais perdeu público", f"{_s1(pior['ganho'])} pt" if pior is not None else "–",
                       html_esc(str(pior["titulo"]).capitalize()[:70]) if pior is not None else "", VERMELHO),
                      ("Intervalos", f"{_s1(itv['tvb'].mean())} pt" if len(itv) else "–",
                       f"variação média da TV Bahia em {len(itv)} intervalos" if len(itv) else "", CINZA)])
                with cartao(f"Matérias de {_rot_dia(dia)}", f"{prog} · audiência e share médios no trecho · <b>ganho</b> = do "
                            f"minuto anterior ao último minuto do trecho · vantagem sobre a {mt['rival'].iloc[0]}"):
                    t = pd.DataFrame({"Horário": mt["ini"] + "–" + mt["fim"], "No ar": mt["titulo"].str.capitalize(),
                                      "Categoria": mt["categoria"].fillna("–"), "Aud.": mt["aud"].round(1), "Shr%": mt["shr"].round(1),
                                      "Ganho": mt["ganho"].round(1), "Vantagem": mt["vantagem"].round(1),
                                      f"{mt['rival'].iloc[0]} exibia": mt["rival_exibia"].fillna("–").astype(str).str.capitalize()})
                    ganho = dict(zip(range(len(t)), t["Ganho"]))
                    t = _fmt1(t, ["Aud.", "Shr%", "Ganho", "Vantagem"])
                    t["Ganho"] = [("+" if g_ > 0 else "") + x_ if x_ != "–" else x_ for g_, x_ in zip(ganho.values(), t["Ganho"])]
                    cor = lambda c_, v: (f"color:{SOBE};font-weight:600" if c_ == "Ganho" and str(v).startswith("+") else   # noqa: E731
                                         f"color:{DESCE};font-weight:600" if c_ == "Ganho" and str(v).startswith("-") else "")
                    tabela_html(t, numericas=["Aud.", "Shr%", "Ganho", "Vantagem"], destaque=cor, indice=False)
                if len(itv):
                    with cartao("Intervalos", "variação do minuto anterior ao fim do intervalo e para onde foi o público"):
                        ti = pd.DataFrame({"Intervalo": itv["ini"] + "–" + itv["fim"], "TV Bahia": itv["tvb"].round(1),
                                           "TVs ligadas (TLE)": itv["tle"].round(1), "Quem mais ganhou": itv["destino"].fillna("–"),
                                           "Ganho": itv["destino_ganho"].round(1)})
                        ti = _fmt1(ti, ["TV Bahia", "TVs ligadas (TLE)", "Ganho"])
                        tabela_html(ti, numericas=["TV Bahia", "TVs ligadas (TLE)", "Ganho"], indice=False)
            # por categoria, num período
            per = st.segmented_control("Período das categorias", ["Período escolhido", "Últimos 30 dias", "Ano"],
                                       default="Últimos 30 dias", key="jor_cat_per2") or "Últimos 30 dias"
            fim_ = dias_sem[-1] if dias_sem else dias[-1]
            ini_ = {"Período escolhido": ini_p, "Últimos 30 dias": fim_ - pd.Timedelta(days=30),
                    "Ano": pd.Timestamp(fim_.year, 1, 1)}[per]
            ds = tuple(d for d in dias if ini_ <= d <= fim_)
            tt, g = _jor_categorias(chave, prog, ds, D)
            with cartao("Que tipo de matéria segura o público", f"{prog} · {rot_per if per == 'Período escolhido' else per.lower()} · share médio das matérias de cada categoria "
                        "menos o share do programa no mesmo dia (o efeito do dia sai da conta)"):
                if g is None or g.empty:
                    st.markdown('<div class="vs">A qualificação de conteúdo não cobre esse período. Envie a planilha de '
                                'qualificação em ⚙ Atualizar dados → 9 · Programas e minuto a minuto.</div>', unsafe_allow_html=True)
                else:
                    g = g.sort_values("dif_shr")
                    fig = go.Figure(go.Bar(x=g["dif_shr"], y=g.index, orientation="h",
                                           marker_color=[SOBE if v >= 0 else DESCE for v in g["dif_shr"]],
                                           text=[f"{_s1(v)} pt · {n} matérias" for v, n in zip(g["dif_shr"], g["materias"])],
                                           textposition="outside", cliponaxis=False,
                                           hovertemplate="<b>%{y}</b>: %{x:+.1f} pt de share vs o programa no dia<extra></extra>"))
                    amp = max(g["dif_shr"].abs().max(), .5)
                    layout(fig, 40 + 34 * len(g)).update_xaxes(ticksuffix=" pt", zeroline=True, zerolinecolor=EIXO, showgrid=True,
                                                                gridcolor=GRADE, range=[min(g["dif_shr"].min(), 0) - amp * .75,
                                                                                        max(g["dif_shr"].max(), 0) + amp * .75])
                    st.plotly_chart(fig, config=CFG, key="jor_cat")
                    q = tt.dropna(subset=["subcategoria"]) if "subcategoria" in tt else pd.DataFrame()
                    if len(q):
                        a = q.groupby("subcategoria")["dif_shr"].mean()
                        b = q.groupby("regiao")["dif_shr"].mean() if "regiao" in q else pd.Series(dtype=float)
                        st.markdown('<div class="vs">' + " · ".join(f"<b>{html_esc(str(k))}</b>: {_s1(v)} pt" for k, v in
                                                                    list(a.items()) + list(b.items())) + "</div>", unsafe_allow_html=True)

    if ver("Desempenho"):
        secao(3, "Desempenho", f"{prog} · {nome_per}, mês e ano contra o período anterior, com as concorrentes")
        ult = dias_sem[-1] if dias_sem else dias[-1]
        def _janela(ini, fim):
            return [d for d in dias if ini <= d <= fim]
        mes_ini = pd.Timestamp(ult.year, ult.month, 1)
        mes_ant_ini = mes_ini - pd.offsets.MonthBegin(1)
        periodos = [("Semana" if eh_semana else f"{rot_per}", _janela(ini_p - pd.Timedelta(days=n_dias), ini_p - pd.Timedelta(days=1)),
                     dias_sem, rot_ant_ + ("" if eh_semana else f", {n_dias} dias")),
                    ("Mês", _janela(mes_ant_ini, mes_ini - pd.Timedelta(days=1)), _janela(mes_ini, ult), f"{rot_mes(mes_ant_ini)}"),
                    ("Ano", _janela(pd.Timestamp(ult.year - 1, 1, 1), pd.Timestamp(ult.year - 1, 12, 31)),
                     _janela(pd.Timestamp(ult.year, 1, 1), ult), str(ult.year - 1))]
        for met, col in (("Audiência", "aud"), ("Share", "shr")):
            linhas = {}
            for nome, ant_, atu_, rot_ant in periodos:
                lin = {}
                for e in [JOR.TVB] + rivais[:2]:
                    v_a = md[(md["emissora"] == e) & md["data"].isin(ant_)][col].mean()
                    v_n = md[(md["emissora"] == e) & md["data"].isin(atu_)][col].mean()
                    lin[f"{e} · antes"], lin[f"{e} · agora"] = v_a, v_n
                linhas[f"{nome} (antes: {rot_ant})"] = lin
            tab = pd.DataFrame(linhas).T.round(1)
            tab.index.name = met
            with cartao(f"{met} média", f"“antes” = {rot_ant_} (mesmo número de dias), mês anterior e ano anterior completo"):
                tabela_html(_fmt1(tab, list(tab.columns)), numericas=list(tab.columns))
        cg = st.columns(2)
        for k, (met, col) in enumerate((("Audiência", "aud"), ("Share", "shr"))):
            with cg[k], cartao(f"{met} mês a mês", f"{prog} · TV Bahia · média dos dias de cada mês"):
                z = tvb.copy()
                z["ano"], z["mes"] = z.index.year, z.index.month
                p = z.groupby(["ano", "mes"])[col].mean().unstack(0)
                fig = go.Figure()
                for i_, a in enumerate(p.columns):
                    fig.add_scatter(x=[MESES_PT_CURTO[m - 1] for m in p.index], y=p[a], name=str(a), mode="lines+markers+text",
                                    text=[_b1(v) for v in p[a]], textposition="top center", textfont=dict(size=9),
                                    line=dict(color=AZUL if a == p.columns.max() else "#86b6ef", width=2.6 if a == p.columns.max() else 1.8))
                layout(fig, 280, legenda=True)
                st.plotly_chart(fig, config=CFG, key=f"jor_mes_{col}")
        cr = st.columns(2)
        for k, (met, col) in enumerate((("Audiência", "aud"), ("Share", "shr"))):
            with cr[k], cartao(f"Top 5 · {met}", f"melhores dias do {prog} no painel (só consolidado)"):
                r = JOR.recordes(MD, prog, col)
                t = pd.DataFrame({"Data": [f"{pd.Timestamp(d):%d/%m/%Y} ({_DIA_SEM[pd.Timestamp(d).dayofweek]})" for d in r["data"]],
                                  "Recorde": r[col].round(1).values})
                tabela_html(_fmt1(t, ["Recorde"]), numericas=["Recorde"], indice=False)
    st.markdown('<div class="rodape">Minuto a minuto: TT Domicílios · Grande Salvador · Kantar IBOPE (Instar). Médias do dia = média '
                'dos minutos do programa; o número oficial do programa pode diferir um pouco. Ganho de uma matéria = audiência no '
                'último minuto dela menos a do minuto anterior ao início.</div>', unsafe_allow_html=True)


MESES_PT_CURTO = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def pagina_minuto():
    if JOR is None:
        st.warning("O arquivo **jornalismo_tv.py** não está no painel: suba-o junto do streamlit_app.py.")
        return
    D, origem, chave = _jor_dados()
    if not D or D.get("MIN") is None or not len(D["MIN"]):
        _sem_dados_jor()
        return
    MD = _jor_media_dia(chave, D)
    c = st.columns([2.2, 1.3, 1.6, 2.2])
    with c[0]:
        prog = _escolhe_programa(D, "mm_prog")
    dias = sorted(pd.to_datetime(MD[MD["programa"] == prog]["data"].unique()), reverse=True)
    with c[1]:
        dia = st.selectbox("Dia", dias, format_func=lambda d: f"{_DIA_SEM[d.dayofweek]} {d:%d/%m/%Y}", key="mm_dia",
                           label_visibility="collapsed")
    with c[2]:
        met = st.segmented_control("Métrica", ["Audiência", "Share"], default="Audiência", key="mm_met",
                                   label_visibility="collapsed") or "Audiência"
    rivais = _rivais(MD, prog)
    m, tipo = JOR.minutos(D["MIN"], dia, prog)
    todas = [e for e in [JOR.TVB] + rivais + [x for x in JOR.AGREGADOS if x != JOR.TLE] + [JOR.TLE] if e in set(m["emissora"].astype(str))]
    padrao = [e for e in [JOR.TVB] + rivais[:2] + ["NI Conteúdo", JOR.TLE] if e in todas]
    with c[3]:
        ems = st.multiselect("Emissoras", todas, default=padrao, key="mm_ems", label_visibility="collapsed",
                             placeholder="Emissoras")
    comparar = st.toggle("Comparar com os 4 mesmos dias da semana anteriores (tracejado)", value=True, key="mm_ref")
    _selo_jor(origem, [tipo])
    col = "aud" if met == "Audiência" else "shr"
    ref, ref_datas = JOR.referencia(D["MIN"], dia, prog) if comparar else (pd.DataFrame(), [])
    noar = D.get("NOAR")
    nd = noar[(noar["data"] == dia) & (noar["programa"] == prog)] if noar is not None and len(noar) else pd.DataFrame()
    secao(1, "Trilho do dia", f"{prog} · {_DIA_SEM[dia.dayofweek]} {dia:%d/%m/%Y} · {tipo}"
          + (f" · tracejado: média de {', '.join(f'{d:%d/%m}' for d in ref_datas)}" if len(ref_datas) else ""))
    fr = JOR.leitura_trilho(m, ref if len(ref) else None, rivais[0] if rivais else None)
    if fr:
        with cartao("Leitura do trilho", "frases geradas pelo painel"):
            st.markdown('<ul class="resumo">' + "".join(f"<li><span>{_virgula(f_)}</span></li>" for f_ in fr)
                        + "</ul>", unsafe_allow_html=True)
    mm = m.assign(emissora=m["emissora"].astype(str))
    pv = mm.pivot_table(index="minuto", columns="emissora", values=col).sort_index()
    x = _hm_dt(pv.index)
    with cartao(f"{met} minuto a minuto", "faixas cinza = intervalos da TV Bahia · passe o mouse para ver o que estava no ar"):
        fig = go.Figure()
        for e in [e for e in ems if e in pv.columns and not (col == "shr" and e == JOR.TLE)]:
            cor = _cor_emis(e, rivais)
            fig.add_scatter(x=x, y=pv[e], name=e, mode="lines", line=dict(color=cor, width=2.8 if e == JOR.TVB else 1.6),
                            hovertemplate=f"<b>{e}</b> · %{{x|%H:%M}}: %{{y:.2f}}<extra></extra>")
            if len(ref) and e in (JOR.TVB, JOR.TLE, rivais[0] if rivais else None):
                r = ref[ref["emissora"].astype(str) == e].set_index("minuto")[col].reindex(pv.index)
                fig.add_scatter(x=x, y=r, name=f"{e} · 4 anteriores", mode="lines", showlegend=False,
                                line=dict(color=cor, width=1.2, dash="dash"), opacity=.75,
                                hovertemplate=f"<b>{e}</b> (média dos 4 anteriores) · %{{x|%H:%M}}: %{{y:.2f}}<extra></extra>")
        if len(nd):
            for r_ in nd[(nd["emissora"] == JOR.TVB) & (nd["item"] == "intervalo")].itertuples():
                fig.add_vrect(x0=_hm_dt([r_.ini])[0], x1=_hm_dt([r_.fim])[0] + pd.Timedelta(minutes=1), fillcolor=CINZA, opacity=.14,
                              line_width=0, layer="below")
        layout(fig, 380, legenda=True).update_xaxes(tickformat="%H:%M", showgrid=True, gridcolor=GRADE)
        if col == "shr":
            fig.update_yaxes(ticksuffix="%")
        st.plotly_chart(fig, config=CFG, key="mm_trilho")
    if len(nd):
        with cartao("O que estava no ar", f"TV Bahia e {rivais[0] if rivais else 'concorrente'} · cada barra é um item da grade"):
            fig = go.Figure()
            cores_item = {"matéria": "#86b6ef", "escalada": AMARELO, "intervalo": CINZA_CLARO, "outro": "#b9a7e8"}
            for e in [JOR.TVB] + ([rivais[0]] if rivais else []):
                z = nd[nd["emissora"].astype(str) == e]
                for item, zz in z.groupby("item"):
                    ini = _hm_dt(zz["ini"]).values
                    fim = (_hm_dt(zz["fim"]) + pd.Timedelta(minutes=1)).values
                    fig.add_bar(y=[e] * len(zz), x=(fim - ini).astype("timedelta64[ms]").astype(float), base=ini, orientation="h",
                                marker_color=cores_item.get(item, CINZA), marker_line=dict(color=CARTAO, width=1), name=item,
                                customdata=np.column_stack([zz["titulo"].str.capitalize(), zz["ini"], zz["fim"]]),
                                hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]}–%{customdata[2]}<extra></extra>",
                                showlegend=e == JOR.TVB)
            layout(fig, 150, legenda=True).update_layout(barmode="overlay", bargap=.35)
            fig.update_xaxes(type="date", tickformat="%H:%M", range=[x.min(), x.max() + pd.Timedelta(minutes=1)])
            fig.update_yaxes(autorange="reversed")
            st.plotly_chart(fig, config=CFG, key="mm_noar")
    elif tipo == "prévia":
        st.markdown('<div class="vs">A prévia não traz o que estava no ar: as matérias aparecem quando chegar o consolidado do dia.</div>',
                    unsafe_allow_html=True)
    secao(2, "Acumulado da semana", "média, minuto a minuto, dos dias úteis da semana do dia escolhido (só consolidado)")
    seg = dia - pd.Timedelta(days=dia.dayofweek)
    w = D["MIN"][(D["MIN"]["programa"] == prog) & (D["MIN"]["data"] >= seg) & (D["MIN"]["data"] < seg + pd.Timedelta(days=5))
                 & (D["MIN"]["tipo"] == "consolidado")]
    if len(w):
        w = w.assign(emissora=w["emissora"].astype(str)).groupby(["minuto", "emissora"])[col].mean().unstack().sort_index()
        with cartao(f"{met} · média de {seg:%d/%m} a {min(seg + pd.Timedelta(days=4), dias[0]):%d/%m}",
                    f"{w.columns.size} séries · {prog}"):
            fig = go.Figure()
            xw = _hm_dt(w.index)
            for e in [e for e in ems if e in w.columns and not (col == "shr" and e == JOR.TLE)]:
                fig.add_scatter(x=xw, y=w[e], name=e, mode="lines", line=dict(color=_cor_emis(e, rivais), width=2.6 if e == JOR.TVB else 1.5),
                                hovertemplate=f"<b>{e}</b> · %{{x|%H:%M}}: %{{y:.2f}}<extra></extra>")
            layout(fig, 320, legenda=True).update_xaxes(tickformat="%H:%M", showgrid=True, gridcolor=GRADE)
            st.plotly_chart(fig, config=CFG, key="mm_semana")
    else:
        st.markdown('<div class="vs">Ainda não há dia consolidado nesta semana (só prévia). Escolha um dia de uma semana anterior para '
                    'ver o acumulado.</div>', unsafe_allow_html=True)
    st.markdown('<div class="rodape">Prévia e consolidado não se misturam: a comparação com os dias anteriores usa só o consolidado. '
                'NI = não identificado; TLE = total de TVs ligadas.</div>', unsafe_allow_html=True)


def pagina_demografico():
    if JOR is None:
        st.warning("O arquivo **jornalismo_tv.py** não está no painel: suba-o junto do streamlit_app.py.")
        return
    D, origem, chave = _jor_dados()
    P = D.get("PERF") if D else None
    if (P is None or not len(P)) and MODO_DEMO and JOR is not None:     # demonstração: o perfil fictício continua valendo
        D, origem = dict(D or {}, PERF=_jor_ficticio()["PERF"]), "fictício"
        P = D["PERF"]
    if P is None or not len(P):
        st.info("Ainda não há perfil do público no painel. Ele virá da exportação do Instar por target (idade, gênero e classe); "
                "assim que tivermos um exemplo desse arquivo, o envio entra em ⚙ Atualizar dados.")
        return
    c = st.columns([2.2, 2.4])
    with c[0]:
        prog = _escolhe_programa(D, "dm_prog")
    with c[1]:
        per = st.segmented_control("Período", ["Última semana", "Último mês", "Ano"], default="Última semana", key="dm_per",
                                   label_visibility="collapsed") or "Última semana"
    if origem == "fictício":
        st.markdown('<div class="vs" style="margin:-2px 0 8px">ⓘ perfil <b>fictício</b> (demonstração). Na versão definitiva, '
                    'vem da exportação do Instar por target.</div>', unsafe_allow_html=True)
    dias = sorted(pd.to_datetime(P["data"].unique()))
    ult = dias[-1]
    if per == "Última semana":          # a última semana com pelo menos 3 dias (a atual pode ter só hoje)
        semanas = sorted({d - pd.Timedelta(days=d.dayofweek) for d in dias}, reverse=True)
        seg = next((s_ for s_ in semanas if sum(s_ <= d < s_ + pd.Timedelta(days=7) for d in dias) >= 3), semanas[0])
        ds = [d for d in dias if seg <= d < seg + pd.Timedelta(days=7)]
        ult = ds[-1]
    else:
        ini = {"Último mês": ult - pd.Timedelta(days=30), "Ano": pd.Timestamp(ult.year, 1, 1)}[per]
        ds = [d for d in dias if ini <= d <= ult]
    p = P[P["data"].isin(ds)]
    por_dia = per == "Última semana"
    secao(1, "Perfil do público", f"{prog} · {ds[0]:%d/%m} a {ult:%d/%m/%Y} · "
          + ("um dia por linha" if por_dia else "os três telejornais lado a lado, média do período"))
    def _empilhado(grupo, ordem, cores, chave_, horizontal):
        z = p[p["grupo"] == grupo]
        if por_dia:
            z = z[z["programa"] == prog]
            linhas = [(_rot_dia(d), g.set_index("segmento")["pct"]) for d, g in z.groupby("data")]
        else:
            linhas = [(pr, g.groupby("segmento")["pct"].mean()) for pr, g in z.groupby("programa")]
        fig = go.Figure()
        for s_, cor in zip(ordem, cores):
            vals = [l[1].get(s_, np.nan) for l in linhas]
            nomes = [l[0] for l in linhas]
            kw = dict(x=vals, y=nomes, orientation="h") if horizontal else dict(x=nomes, y=vals)
            fig.add_bar(name=s_, marker_color=cor, text=[f"{v:.0f}" if v >= 6 else "" for v in vals], textposition="inside",
                        insidetextanchor="middle", textfont=dict(size=10, color="#fff"),
                        hovertemplate=f"<b>{s_}</b> · %{{{'y' if horizontal else 'x'}}}: %{{{'x' if horizontal else 'y'}:.1f}}%<extra></extra>", **kw)
        layout(fig, max(190, 90 + 38 * len(linhas)) if horizontal else 280, legenda=True).update_layout(barmode="stack", bargap=.25)
        if horizontal:
            fig.update_yaxes(autorange="reversed")
            fig.update_xaxes(ticksuffix="%", range=[0, 100])
        else:
            fig.update_yaxes(ticksuffix="%", range=[0, 100])
        st.plotly_chart(fig, config=CFG, key=chave_)
    with cartao("Idade (%)", "parcela do público do programa em cada faixa"):
        _empilhado("Idade", JOR.FAIXAS_IDADE, ["#e34948", "#eb6834", "#eda100", "#1baf7a", "#2a78d6", "#4b2a8a", "#a64dff"],
                   "dm_idade", True)
    cc = st.columns(2)
    with cc[0], cartao("Gênero (%)"):
        _empilhado("Gênero", ["Homens", "Mulheres"], ["#1f3a8a", "#e87ba4"], "dm_genero", False)
    with cc[1], cartao("Classe social (%)"):
        _empilhado("Classe", JOR.CLASSES, ["#0b2e13", "#1b5e20", "#2e7d32", "#5cc35f"], "dm_classe", False)
    ind = P[(P["grupo"] == "Indivíduos") & (P["programa"] == prog) & P["data"].isin(ds)].sort_values("data")
    if len(ind):
        with cartao("Audiência em total de indivíduos (%)", f"{prog} · cada ponto é um dia"):
            fig = go.Figure(go.Scatter(x=[_rot_dia(d) for d in ind["data"]] if por_dia else ind["data"], y=ind["pct"],
                                       mode="lines+markers" + ("+text" if por_dia else ""), text=[_b1(v) for v in ind["pct"]],
                                       textposition="top center", line=dict(color=TINTA, width=2),
                                       hovertemplate="%{x}: %{y:.1f}%<extra></extra>"))
            layout(fig, 240)
            st.plotly_chart(fig, config=CFG, key="dm_ind")
    secao(2, "Afinidade", f"o perfil do {prog} comparado com a média dos telejornais no mesmo período (100 = igual à média)")
    af = JOR.afinidade(P, prog, ds)
    if len(af):
        with cartao("Índice de afinidade", "acima de 100: o grupo pesa mais no público deste programa do que na média dos telejornais"):
            af = af.assign(rot=af["grupo"] + " · " + af["segmento"])
            fig = go.Figure(go.Bar(x=af["indice"] - 100, y=af["rot"], base=100, orientation="h",
                                   marker_color=[SOBE if v >= 100 else DESCE for v in af["indice"]],
                                   customdata=np.column_stack([af["pct"], af["media"]]),
                                   hovertemplate="<b>%{y}</b>: índice %{x:.0f}<br>programa %{customdata[0]:.1f}% · média "
                                                 "%{customdata[1]:.1f}%<extra></extra>"))
            layout(fig, 60 + 22 * len(af)).update_xaxes(showgrid=True, gridcolor=GRADE)
            fig.add_vline(x=100, line_color=EIXO)
            fig.update_yaxes(autorange="reversed")
            st.plotly_chart(fig, config=CFG, key="dm_afin")
    secao(3, "Evolução do perfil", f"{prog} · média de cada mês · escolha os grupos")
    z = P[(P["programa"] == prog) & P["grupo"].isin(["Idade", "Gênero", "Classe"])].copy()
    z["mes"] = pd.to_datetime(z["data"]).dt.to_period("M").dt.to_timestamp()
    # grupos que dá para acompanhar: cada segmento da planilha e duas somas úteis
    SOMAS = {"18 a 34 anos": ["18-24", "25-34"], "Classe C (C1 + C2)": ["C1", "C2"]}
    opcoes = ([f"Idade · {f_}" for f_ in JOR.FAIXAS_IDADE] + ["Idade · 18 a 34 anos"] + ["Gênero · Mulheres", "Gênero · Homens"]
              + [f"Classe · {c_}" for c_ in JOR.CLASSES] + ["Classe · Classe C (C1 + C2)"])
    padrao = ["Idade · 60+", "Idade · 18 a 34 anos", "Classe · AB", "Gênero · Mulheres"]
    sel = st.multiselect("Grupos", opcoes, default=padrao, key="dm_evol_sel", label_visibility="collapsed",
                         placeholder="Escolha os grupos (idade, gênero, classe)") or padrao[:1]
    por_dia = z.groupby(["mes", "data", "segmento"])["pct"].sum().unstack()      # um valor por dia e segmento
    serie = {}
    for rot in sel:
        seg_ = rot.split(" · ", 1)[1]
        cols_ = [c_ for c_ in SOMAS.get(seg_, [seg_]) if c_ in por_dia.columns]
        if cols_:
            serie[rot] = por_dia[cols_].sum(axis=1, min_count=1).groupby(level="mes").mean()
    paleta = ["#a64dff", "#eda100", "#0b2e13" if not ESCURO else "#5cc35f", "#e87ba4", "#2a78d6", "#1baf7a", "#e34948",
              "#8c564b", "#00a3a3", "#4b2a8a", "#7b5cff", "#c0504d", "#52514e", "#b07d00"]
    with cartao("Grupos acompanhados", "% do público do programa em cada grupo · média dos dias de cada mês"):
        fig = go.Figure()
        for k_, (rot, v) in enumerate(serie.items()):
            fig.add_scatter(x=[rot_mes(m) for m in v.index], y=v.values, name=rot.split(" · ", 1)[1], mode="lines+markers",
                            line=dict(color=paleta[k_ % len(paleta)], width=2),
                            hovertemplate=f"<b>{rot}</b> · %{{x}}: %{{y:.1f}}%<extra></extra>")
        layout(fig, 300, legenda=True).update_yaxes(ticksuffix="%")
        st.plotly_chart(fig, config=CFG, key="dm_evol")


for _nome, _func in (("Programas", pagina_jornalismo), ("Minuto a minuto", pagina_minuto), ("Demográfico", pagina_demografico)):
    with paginas[ABAS.index(_nome)], _remonta(_nome):
        st.session_state["_aba_atual"] = _nome
        if _calcula(_nome):
            _aba_segura(_nome, _func, indice=True)


if _PH_ALERTAS is not None:                    # cartão de alertas da Visão geral, agora com todos os dados carregados
    with _PH_ALERTAS:
        _aba_segura("Alertas", _cartao_alertas)


# =================================================================================== PÁGINA 5 · ATUALIZAR DADOS
@protegido("rodada_diaria.excluir", "tv_rodadas", detalhe=lambda nome, *a, **k: dict(recurso_id=nome))
def _excluir_rodada_diaria(nome):
    """Exclui uma rodada do modelo diário: no banco (tv_rodadas) ou, na demonstração, o arquivo da sessão."""
    if _banco_ativo():
        banco.excluir("tv_rodadas", nome_arquivo=nome)
    for pasta in (PASTA_DIARIAS, PASTA_RODADAS_BANCO):
        cam = os.path.join(pasta, os.path.basename(nome))
        if os.path.exists(cam):
            os.remove(cam)
    return nome


def _permissao_ok(chave=None):
    """Permissão para gravar (login corporativo, permissão "atualizar"). A negativa vai para a auditoria."""
    if pode_gravar():
        return True
    registra("painel.gravar", resultado="negado", recurso_tipo="painel", erro_codigo="sem_permissao_atualizar")
    return False


def _detalhe_gravacao(caminho, conteudo=None, msg=None, *a, **k):
    """Nome da ação na auditoria conforme o arquivo gravado."""
    nome = os.path.basename(str(caminho))
    if os.path.abspath(str(caminho)) == os.path.abspath(ARQ_PAR):
        return dict(acao="parametros.salvar", recurso_tipo="painel_parametros", recurso_id="tv", recurso_rotulo=msg)
    if nome.lower().endswith(".xlsx"):
        acao = "rodada_diaria.upload" if "diario" in nome.lower() else "rodada.upload"
        return dict(acao=acao, recurso_tipo="tv_rodadas", recurso_id=nome, recurso_rotulo=msg)
    return dict(acao="arquivo.salvar", recurso_tipo="arquivo", recurso_id=nome, recurso_rotulo=msg)


@protegido("arquivo.salvar", "arquivo", detalhe=_detalhe_gravacao)
def _gravar(caminho, conteudo, msg):
    """Grava no banco de dados (e na pasta de trabalho local). Devolve True/False, ou None na demonstração."""
    os.makedirs(os.path.dirname(caminho) or ".", exist_ok=True)
    with open(caminho, "wb") as fh:
        fh.write(conteudo)
    if MODO_DEMO:
        return None                                   # demonstração: vale só nesta sessão do app
    if _banco_ativo():
        try:
            if os.path.abspath(caminho) == os.path.abspath(ARQ_PAR):
                banco.salvar_parametros("tv", {k: v for k, v in json.loads(conteudo.decode("utf-8")).items() if k != "senha"})
            elif caminho.lower().endswith(".xlsx"):
                banco.gravar_rodada(os.path.basename(caminho), conteudo)
            return True
        except Exception as ex:
            st.session_state["msg_erro"] = f"Não consegui gravar no banco de dados ({ex.__class__.__name__})."
            return False
    return None


def _salvar_par(par, msg):
    _gravar(ARQ_PAR, json.dumps(par, ensure_ascii=False, indent=2).encode("utf-8"), msg)


@protegido("audiencia.upload", "tv_audiencia_mensal")
def _salvar_base(nova, descricao, enviados=None):
    """Grava a base mensal. Com o banco ligado, as linhas enviadas vão para a tabela tv_audiencia_mensal (substitui pela
    chave programa + métrica + mês); na demonstração, a base inteira vai para o CSV local (com cópia da anterior)."""
    if _banco_ativo() and not MODO_DEMO:
        try:
            banco.gravar("tv_audiencia_mensal", (enviados if enviados is not None else nova).reindex(columns=tv.COLUNAS))
        except Exception as ex:
            st.session_state["msg_erro"] = f"Não consegui gravar os dados mensais no banco de dados ({ex.__class__.__name__})."
            return False
        par = dict(PAR)
        par["dados"] = {"descricao": descricao, "atualizado_em": datetime.now().strftime("%d/%m/%Y %H:%M")}
        _salvar_par(par, f"Parâmetros: {descricao}")
        return True
    os.makedirs("backups", exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    if os.path.exists(ARQ_BASE):
        bk = os.path.join("backups", f"tv_mensal_{ts}.csv")
        shutil.copy(ARQ_BASE, bk)
    tv.gravar_base(nova, ARQ_BASE)
    _gravar(ARQ_BASE, open(ARQ_BASE, "rb").read(), f"Base mensal: {descricao}")
    par = dict(PAR)
    par["dados"] = {"descricao": descricao, "atualizado_em": datetime.now().strftime("%d/%m/%Y %H:%M")}
    _salvar_par(par, f"Parâmetros: {descricao}")


def _recarrega(msg):
    _usa("envio", msg[:120])
    st.cache_data.clear()
    st.session_state["msg_ok"] = msg
    st.session_state["up_nonce"] = st.session_state.get("up_nonce", 0) + 1
    st.rerun()


@protegido("concorrencia.upload", "tv_concorrencia", detalhe=lambda novo, m, nome, *a, **k: dict(recurso_id=nome))
def _salvar_conc(novo, mesclada, nome):
    """Grava a concorrência: no banco (só as linhas enviadas, pela chave) ou, na demonstração, no CSV local."""
    if _banco_ativo():
        try:
            banco.gravar("tv_concorrencia", novo)
            return True
        except Exception as ex:
            st.session_state["msg_erro"] = f"Não consegui gravar no banco de dados ({ex.__class__.__name__})."
            return False
    os.makedirs(os.path.dirname(ARQ_CONC), exist_ok=True)
    mesclada.to_csv(ARQ_CONC, index=False)
    return None


@protegido("futebol.upload", "tv_futebol", detalhe=lambda novo, m, nome, *a, **k: dict(recurso_id=nome))
def _salvar_fut(novo, mesclada, nome):
    """Grava os jogos: no banco (só as linhas enviadas, pela chave) ou, na demonstração, no CSV local."""
    if _banco_ativo():
        try:
            banco.gravar("tv_futebol", novo)
            return True
        except Exception as ex:
            st.session_state["msg_erro"] = f"Não consegui gravar no banco de dados ({ex.__class__.__name__})."
            return False
    os.makedirs(os.path.dirname(ARQ_FUT), exist_ok=True)
    mesclada.to_csv(ARQ_FUT, index=False)
    return None


def pagina_atualizar():
    for k, fn in (("msg_ok", st.success), ("msg_erro", st.error)):
        if st.session_state.get(k):
            fn(st.session_state.pop(k))
    N = st.session_state.get("up_nonce", 0)
    ult = BASE["mes"].max() if len(BASE) else None
    _cortes = {f: _corte_diario(f) for f in diario.FAIXAS}
    kpis([("Modelo diário", " · ".join(f"{f[:2]} {c:%d/%m}" for f, c in _cortes.items() if c is not None) or "–",
           "faixas · dados até, por faixa (6h e 7h às 24h)", TOPO),
          ("Modelo mensal", f"{CORTE:%d/%m/%Y}" if CORTE is not None else "–", f"programas · {ATIVA or 'nenhuma rodada'}", AZUL),
          ("Base mensal", rot_mes(ult) if ult is not None else "–",
           f"{BASE.groupby(['programa', 'metrica']).ngroups} séries · {PAR.get('dados', {}).get('descricao', '')}", AZUL),
          ("Onde fica salvo", "Banco de dados" if _banco_ativo() else "Só nesta sessão",
           "banco da empresa" if _banco_ativo() else "demonstração: perde-se quando o app reinicia", CINZA)])
    tem_senha = False                       # login corporativo: sem senha (a permissão vem do gateway)
    if MODO_DEMO:
        st.segmented_control("Simular perfil (só na demonstração)", list(PERFIS_DEMO), default="Pode atualizar",
                             key="perfil_demo", help="No Labs, quem é o usuário e o que ele pode fazer vem do login corporativo.")
    _u = usuario_atual()
    if not pode_gravar():
        quem = f"{_u.nome} ({_u.email})" if _u else "Usuário não identificado"
        st.warning(f"**{quem}** · Seu perfil permite apenas consulta: os dados aparecem normalmente, mas não é possível "
                   f"enviar planilhas nem alterar parâmetros. Para receber o acesso, fale com a TI.")
        return
    if _u:
        st.caption(f"Conectado como **{_u.nome}** ({_u.email}) · " + ("na demonstração, nada é gravado de verdade." if MODO_DEMO
                   else "as alterações feitas aqui ficam registradas na auditoria."))

    c1, c2 = st.columns(2)
    # ---- 1. nova rodada
    with c1, cartao("1 · Enviar uma rodada da projeção",
                    "faixas: a planilha do notebook diário (projecao_AAAA_6h24h_diario_AAAAMMDD.xlsx ou …_7h24h_…) · "
                    "programas: a planilha do notebook mensal (resultado_projecao_*.xlsx). O painel reconhece qual é qual."):
        up = st.file_uploader("Planilha de resultado", type=["xlsx"], key=f"up_rod_{N}",
                              help="modelo diário das faixas (projecao_2026_6h24h_diario_*.xlsx / …7h24h…) ou modelo mensal "
                                   "dos programas (resultado_projecao_*.xlsx)")
        if up is not None and diario.eh_rodada_diaria(up):
            try:
                rd = diario.ler_rodada_diaria(up, up.name)
                up.seek(0)
                x = rd["res"]
                st.markdown(f"<div class='leitura'>Modelo diário · <b>{rd['faixa']}</b> · dados até <b>{rd['corte']:%d/%m/%Y}</b><br>"
                            + "<br>".join(f"{m}: fechamento {br(x.loc[m, 'fechamento'])}, chance da meta 100% {tv.fmt_p(x.loc[m, 'P(100%)'])}"
                                          for m in x.index) + "</div>", unsafe_allow_html=True)
                if st.button("Salvar a rodada do modelo diário", type="primary", key="bt_rd"):
                    if not _permissao_ok("pw_rd"):
                        st.error("Seu perfil permite apenas consulta.")
                    else:
                        destino = os.path.join(PASTA_DIARIAS, os.path.basename(up.name))
                        _gravar(destino, up.getvalue(), f"Modelo diário {rd['faixa']} com dados até {rd['corte']:%d/%m/%Y}")
                        st.cache_data.clear()
                        st.session_state["msg_ok"] = f"Rodada do modelo diário ({rd['faixa']}) salva."
                        st.rerun()
            except Exception as ex:
                st.error(f"Não consegui ler a planilha do modelo diário: {ex}")
            up = None
        if up is not None:
            try:
                Rn = tv.ler_resultado(up)
                m = Rn["meta"]
                st.markdown(f"<div class='leitura'>Dados até <b>{m['corte']:%d/%m/%Y}</b> · projeção de <b>{m['meses_rest']}</b> · "
                            f"{len(_so_programas(Rn)['fech'])} séries de programas · comparação com a rodada de {m.get('anterior', '–')}"
                            + "</div>", unsafe_allow_html=True)
                destino = os.path.join(PASTA_RODADAS, f"rodada_{m['corte']:%Y-%m-%d}.xlsx")
                if os.path.exists(destino):
                    st.markdown(f"<div class='aviso'>Já existe uma rodada com dados até {m['corte']:%d/%m/%Y}: ela será substituída.</div>",
                                unsafe_allow_html=True)
                if st.button("Adicionar rodada", type="primary", key="bt_rod"):
                    if not _permissao_ok("pw_rod"):
                        st.error("Seu perfil permite apenas consulta.")
                    else:
                        _gravar(destino, up.getvalue(), f"Rodada da projeção com dados até {m['corte']:%d/%m/%Y}")
                        par = dict(PAR)
                        par["rodada_ativa"] = None          # volta a usar a mais recente
                        _salvar_par(par, "Rodada ativa: mais recente")
                        _recarrega(f"Rodada com dados até {m['corte']:%d/%m/%Y} adicionada e em uso.")
            except Exception as ex:
                st.error(f"Não consegui ler a planilha: {ex}")

    # ---- 2. dados mensais
    with c2, cartao("2 · Enviar dados mensais",
                    "a planilha consolidada do ano (ex.: prog_e_faixa_jan_a_set.xlsx): nome da faixa/programa na 1ª linha, "
                    "AUDIÊNCIA e SHARE na 2ª e o mês à esquerda de cada bloco. Meses revisados pela Kantar substituem os antigos. "
                    "Também aceita a planilha do Instar com a coluna Datas e Rat%/Shr% (uma aba por faixa, ex.: 07h às 24h)."):
        if _banco_ativo() and not MODO_DEMO:
            st.markdown('<div class="vs">Os meses enviados aqui são gravados na tabela <b>tv_audiencia_mensal</b> do banco '
                        '(substituem os mesmos meses) e ficam na auditoria. A carga da TI continua funcionando em paralelo.</div>',
                        unsafe_allow_html=True)
        if True:
            up = st.file_uploader("Planilha consolidada", type=["xlsx"], key=f"up_mes_{N}")
            ano_up = st.number_input("Ano da planilha", min_value=2015, max_value=2100, value=int(ANO), step=1, key="ano_up")
            if up is not None:
                try:
                    novo, ign = tv.ler_consolidado(up, int(ano_up))
                    if novo.empty:                       # formato "Datas × Rat%/Shr%", uma aba por faixa (ex.: 07h às 24h)
                        up.seek(0)
                        novo, ign = tv.ler_por_datas(up), []
                    novo["origem"] = f"{up.name}"
                    if novo.empty:
                        st.error("Não encontrei meses nem programas conhecidos na planilha.")
                    else:
                        m, n, a = tv.mesclar(BASE, novo)
                        st.markdown(f"<div class='leitura'>{novo['programa'].nunique()} faixas/programas · meses de "
                                    f"{rot_mes(novo['mes'].min())} a {rot_mes(novo['mes'].max())} · <b>{len(n)}</b> valores novos · "
                                    f"<b>{len(a)}</b> alterados" + (f"<br>Ignorados (não são da Globo/TV Bahia): {', '.join(ign)}" if ign else "")
                                    + "</div>", unsafe_allow_html=True)
                        if len(a):
                            t = a[["programa", "metrica", "mes", "valor_ant", "valor"]].copy()
                            t["mes"] = t["mes"].map(rot_mes)
                            t["dif"] = t["valor"] - t["valor_ant"]
                            st.dataframe(t.rename(columns={"valor_ant": "antes", "valor": "agora"}).style.format(
                                {"antes": "{:.2f}", "agora": "{:.2f}", "dif": "{:+.2f}"}, decimal=","), hide_index=True,
                                width="stretch", height=min(40 + 35 * len(t), 240))
                        if st.button("Aplicar atualização", type="primary", key="bt_mes", disabled=not (len(n) or len(a))):
                            if not _permissao_ok("pw_mes"):
                                st.error("Seu perfil permite apenas consulta.")
                            else:
                                if _salvar_base(m, f"upload {up.name}", enviados=novo) is not False:
                                    _recarrega(f"Base mensal atualizada: {len(n)} novos, {len(a)} alterados.")
                except Exception as ex:
                    st.error(f"Não consegui ler a planilha: {ex}")

        # ---- 3. rodadas

    with cartao("3 · Rodadas do modelo diário", "o painel mostra a mais recente de cada faixa; as anteriores podem ser escolhidas "
                "na aba Projeções e metas"):
        rods_d, erros_d = carregar_diarias(_assinatura_diarias())
        linhas = [{"Faixa": f, "Dados até": f"{r['corte']:%d/%m/%Y}" if r["corte"] is not None else "–", "Arquivo": r["nome"]}
                  for f in diario.FAIXAS for r in rods_d.get(f, [])]
        linhas += [{"Faixa": "erro de leitura", "Dados até": "", "Arquivo": f"{k} ({v[:60]})"} for k, v in erros_d.items()]
        if linhas:
            st.dataframe(pd.DataFrame(linhas), hide_index=True, width="stretch")
            nomes = [l["Arquivo"] for l in linhas if l["Faixa"] != "erro de leitura"]
            c = st.columns([2.4, 1])
            esc = c[0].selectbox("Rodada", nomes, key="rd_del_esc") if nomes else None
            if esc and c[1].button("Excluir esta rodada", key="bt_rd_del"):
                if not _permissao_ok("pw_rd_del"):
                    st.error("Seu perfil permite apenas consulta.")
                else:
                    _excluir_rodada_diaria(esc)
                    carregar_diarias.clear()
                    st.session_state["msg_ok"] = f"Rodada {esc} excluída."
                    st.rerun()
        else:
            st.markdown('<div class="vs">Nenhuma rodada do modelo diário ainda.</div>', unsafe_allow_html=True)

    with cartao("4 · Rodadas do modelo mensal (programas)", "escolha qual rodada os programas mostram ou exclua uma rodada"):
        linhas = []
        for nome in rodadas_disponiveis():
            nm = os.path.basename(nome)
            info = RODADAS.get(nm, {})
            if "erro" in info:
                linhas.append({"Arquivo": nm, "Dados até": "erro de leitura", "Projeção de": info["erro"][:60], "Séries": "", "Em uso": ""})
            else:
                mm = info.get("meta", {})
                linhas.append({"Arquivo": nm, "Dados até": f"{mm['corte']:%d/%m/%Y}" if mm.get("corte") is not None else "–",
                               "Projeção de": mm.get("meses_rest", ""), "Séries": len(info.get("fech", [])),
                               "Em uso": "✔" if nm == ATIVA else ""})
        if linhas:
            st.dataframe(pd.DataFrame(linhas), hide_index=True, width="stretch")
        ops = ["(mais recente, automático)"] + list(_ord)
        atual = PAR.get("rodada_ativa") if PAR.get("rodada_ativa") in _ord else ops[0]
        c = st.columns([2, 1, 1])
        esc = c[0].selectbox("Rodada exibida", ops, index=ops.index(atual), key="rod_esc")
        if c[1].button("Usar esta rodada", key="bt_rod_usar"):
            if not _permissao_ok("pw_rodg"):
                st.error("Seu perfil permite apenas consulta.")
            else:
                par = dict(PAR)
                par["rodada_ativa"] = None if esc.startswith("(") else esc
                _salvar_par(par, f"Rodada exibida: {esc}")
                _recarrega(f"O painel agora mostra: {esc}.")
        if c[2].button("Excluir esta rodada", key="bt_rod_del", disabled=esc.startswith("(")):
            if not _permissao_ok("pw_rodg"):
                st.error("Seu perfil permite apenas consulta.")
            else:
                cam = caminho_rodada(esc)
                os.remove(cam)
                registra("rodada.excluir", recurso_tipo="tv_rodadas", recurso_id=esc)
                if _banco_ativo():
                    banco.excluir("tv_rodadas", nome_arquivo=esc)
                if PAR.get("rodada_ativa") == esc:
                    par = dict(PAR)
                    par["rodada_ativa"] = None
                    _salvar_par(par, "Rodada exibida: mais recente")
                _recarrega(f"Rodada {esc} excluída.")

    c1, c2 = st.columns(2)
    # ---- 5. metas mensais do BI (programas)
    with c1, cartao("5 · Metas mensais do BI (programas)", "usadas só nos gráficos dos programas (os quadrados pretos); "
                    "as metas anuais vêm da rodada"):
        regs = [{"série": k, "mês": m, "meta": v} for k, d in PAR.get("metas_mensais_bi", {}).items() for m, v in d.items()]
        ops_s = [f"{p}|{m}" for p in tv.PROGRAMAS if p not in diario.FAIXAS for m in tv.METRICAS]
        ed = st.data_editor(pd.DataFrame(regs, columns=["série", "mês", "meta"]), num_rows="dynamic", hide_index=True,
                            width="stretch", key=f"ed_bi_{N}",
                            column_config={"série": st.column_config.SelectboxColumn("série", options=ops_s, required=True),
                                           "mês": st.column_config.TextColumn("mês (AAAA-MM)", required=True),
                                           "meta": st.column_config.NumberColumn("meta 100%", format="%.2f", required=True)})
        if st.button("Salvar metas mensais", key="bt_bi"):
            if not _permissao_ok("pw_bi"):
                st.error("Seu perfil permite apenas consulta.")
            else:
                novo = {}
                for _, r in ed.dropna().iterrows():
                    novo.setdefault(r["série"], {})[str(r["mês"])[:7]] = float(r["meta"])
                par = dict(PAR)
                par["metas_mensais_bi"] = novo
                _salvar_par(par, "Metas mensais do BI")
                _recarrega("Metas mensais salvas.")

    # ---- 6. versões anteriores
    with c2, cartao("6 · Versões anteriores da base mensal", "cada atualização guarda uma cópia da base anterior"):
        bks = sorted(glob.glob(os.path.join("backups", "tv_mensal_*.csv")), reverse=True)
        if _banco_ativo() and not MODO_DEMO:
            st.markdown('<div class="vs">Com o banco de dados, as versões anteriores ficam no backup do banco, com a TI. '
                        'Cada envio fica registrado na auditoria.</div>', unsafe_allow_html=True)
        elif not bks:
            st.markdown('<div class="vs">Nenhuma versão anterior ainda.</div>', unsafe_allow_html=True)
        else:
            rot = lambda b: datetime.strptime(os.path.basename(b)[10:25], "%Y%m%d_%H%M%S").strftime("%d/%m/%Y %H:%M:%S")  # noqa: E731
            b = st.selectbox("Versão", bks, format_func=rot, key="bk_sel")
            if st.button("Restaurar esta versão", key="bt_bk"):
                if not _permissao_ok("pw_bk"):
                    st.error("Seu perfil permite apenas consulta.")
                else:
                    _salvar_base(tv.ler_base(b), f"restaurada a versão de {rot(b)}")
                    _recarrega(f"Versão de {rot(b)} restaurada.")

    # ---- 7. concorrência
    with cartao("7 · Concorrência",
                "planilha modelo: Mês, Recorte (faixa ou programa = horário do programa), Emissora, Rat%, Shr% · .xlsx ou .csv. "
                "Mês+recorte+emissora já existentes são substituídos."):
        cc = st.columns([1, 3])
        cc[0].download_button("⬇️ Planilha modelo", concorrencia.modelo_xlsx(), "modelo_concorrencia_tv.xlsx", key="cc_modelo")
        if len(CONC):
            cc[1].markdown(f'<div class="vs" style="margin-top:8px">No painel: {len(CONC):,} linhas · '
                           f'{CONC["emissora"].nunique()} emissoras · {CONC["recorte"].nunique()} recortes · '
                           f'{rot_mes(CONC["mes"].min())} a {rot_mes(CONC["mes"].max())}</div>'.replace(",", "."), unsafe_allow_html=True)
        up = st.file_uploader("Planilha de concorrência", type=["xlsx", "csv"], key=f"up_cc_{N}")
        if up is not None:
            try:
                novo, avisos = concorrencia.ler_planilha(up, up.name)
                for a in avisos:
                    st.warning(a)
                if not novo.empty:
                    m, n, a = concorrencia.mesclar(CONC, novo)
                    st.markdown(f"<div class='leitura'>{len(novo)} linhas · {novo['emissora'].nunique()} emissoras · "
                                f"{novo['recorte'].nunique()} recortes · {rot_mes(novo['mes'].min())} a {rot_mes(novo['mes'].max())} · "
                                f"<b>{n}</b> novas · <b>{a}</b> alteradas</div>", unsafe_allow_html=True)
                    if st.button("Gravar concorrência", type="primary", key="bt_cc", disabled=not (n or a)):
                        if not _permissao_ok("pw_cc"):
                            st.error("Seu perfil permite apenas consulta.")
                        elif _salvar_conc(novo, m, up.name) is not False:
                            st.session_state.pop("cc_per", None)              # o período passa a ir até o mês mais recente
                            _recarrega(f"Concorrência atualizada: {n} linhas novas, {a} alteradas.")
            except Exception as ex:
                st.error(f"Não consegui ler a planilha: {ex}")


    # ---- 8. futebol
    with cartao("8 · Futebol",
                "exportação do Instar Analytics (\"Competição de Faixas Horárias\", abas de Rat% e Shr%) ou tabelas do BI de "
                "partidas · .xlsx ou .csv. Todos os campeonatos entram (a aba abre em Série A e Seleção); transmissões já "
                "existentes (data + hora + partida + emissora) são substituídas."):
        cf = st.columns([1, 3])
        cf[0].download_button("⬇️ Planilha modelo", futebol.modelo_xlsx(), "modelo_futebol_tv.xlsx", key="fu_modelo")
        if len(FUT):
            nj = FUT[futebol.JOGO].drop_duplicates().shape[0]
            cf[1].markdown(f'<div class="vs" style="margin-top:8px">No painel: {nj} jogos · '
                           f'{", ".join(CURTO_COMP.get(c, c) for c in futebol.COMPETICOES if c in set(FUT["competicao"]))} · '
                           f'{_dmy(FUT["data"].min())} a {_dmy(FUT["data"].max())}</div>', unsafe_allow_html=True)
        upf = st.file_uploader("Planilha de futebol", type=["xlsx", "csv"], key=f"up_fu_{N}")
        if upf is not None:
            try:
                novo, avisos = futebol.ler_planilha(upf, upf.name)
                for a in avisos:
                    st.warning(a)
                if not novo.empty:
                    m, n, a = futebol.mesclar(FUT, novo)
                    nj = novo[futebol.JOGO].drop_duplicates()
                    st.markdown(f"<div class='leitura'>{len(nj)} jogos · "
                                f"{', '.join(f'{CURTO_COMP.get(c, c)}: {k}' for c, k in novo.drop_duplicates(futebol.JOGO)['competicao'].value_counts().items())}"
                                f" · {_dmy(novo['data'].min())} a {_dmy(novo['data'].max())} · <b>{n}</b> novos · <b>{a}</b> alterados</div>",
                                unsafe_allow_html=True)
                    if st.button("Gravar jogos", type="primary", key="bt_fu", disabled=not (n or a)):
                        if not _permissao_ok("pw_fu"):
                            st.error("Seu perfil permite apenas consulta.")
                        elif _salvar_fut(novo, m, upf.name) is not False:
                            st.session_state.pop("fu_per", None)              # o período passa a ir até o jogo mais recente
                            _recarrega(f"Futebol atualizado: {n} jogos novos, {a} alterados.")
            except Exception as ex:
                st.error(f"Não consegui ler a planilha: {ex}")

    if JOR is not None:
        _envio_jornalismo(N)


@st.cache_data(show_spinner="Lendo os arquivos de jornalismo…", max_entries=3)
def _jor_le(itens):
    import io as _io
    arqs = []
    for nome, bruto in itens:
        b = _io.BytesIO(bruto)
        b.name = nome
        arqs.append(b)
    return JOR.ler_arquivos(arqs)


def _envio_jornalismo(N):
    env = st.session_state.get("jor_enviado")
    with cartao("9 · Programas e minuto a minuto",
                "minuto a minuto como vem do Instar (consolidado \"JM x BAHIA NO AR - dd.mm.aaaa\" ou \"PRÉVIA JM dd.mm.aaaa\") e a "
                "planilha de qualificação de conteúdo · vários .xlsx de uma vez ou o .zip com as pastas dos meses. O consolidado "
                "de um dia substitui a prévia do mesmo dia."):
        if MODO_DEMO:
            st.markdown('<div class="vs">Na demonstração, os arquivos enviados ficam <b>só na sua sessão</b> (ninguém mais vê e '
                        'somem ao fechar o navegador) e substituem os dados fictícios das abas Programas e Minuto a minuto.</div>',
                        unsafe_allow_html=True)
        if env:
            M_ = env["MIN"]
            c_ = st.columns([4, 1])
            c_[0].markdown(f'<div class="vs" style="margin-top:6px">Nesta sessão: {M_["data"].nunique()} dias · '
                           f'{", ".join(sorted(set(M_["programa"].astype(str))))} · {M_["data"].min():%d/%m/%Y} a '
                           f'{M_["data"].max():%d/%m/%Y} · {len(env["QUAL"]) if env.get("QUAL") is not None else 0} matérias qualificadas</div>',
                           unsafe_allow_html=True)
            if c_[1].button("Limpar", key="bt_jor_limpa", help="Apaga os arquivos enviados nesta sessão"
                            + (" e volta aos dados fictícios" if MODO_DEMO else "")):
                st.session_state.pop("jor_enviado", None)
                st.session_state["jor_versao"] = st.session_state.get("jor_versao", 0) + 1
                _recarrega("Arquivos de jornalismo removidos da sessão.")
        ups = st.file_uploader("Arquivos de jornalismo", type=["xlsx", "zip"], accept_multiple_files=True, key=f"up_jor_{N}")
        if not ups:
            return
        r = _jor_le(tuple((u.name, u.getvalue()) for u in ups))
        M_ = r["MIN"]
        tipos = pd.Series([t for _, t in r["lidos"]]).value_counts()
        if not len(M_) and not len(r["QUAL"]):
            for a in r["avisos"]:
                st.warning(a)
            if not r["avisos"]:
                st.error("Não reconheci nenhum arquivo de jornalismo"
                         + (f" ({', '.join(r['ignorados'][:5])})" if r["ignorados"] else "") + ".")
            return
        partes = [f"{n} {t}" for t, n in tipos.items()]
        if len(M_):
            partes.append(f"{M_['data'].nunique()} dias de {M_['data'].min():%d/%m/%Y} a {M_['data'].max():%d/%m/%Y}")
        if len(r["QUAL"]):
            partes.append(f"{len(r['QUAL'])} matérias qualificadas")
        st.markdown("<div class='leitura'>" + " · ".join(partes) + "</div>", unsafe_allow_html=True)
        for a in r["avisos"]:
            st.warning(a)
        if r["ignorados"]:
            st.caption("Não reconhecidos (ficaram de fora): " + ", ".join(r["ignorados"][:12]) + ("…" if len(r["ignorados"]) > 12 else ""))
        if st.button("Gravar", type="primary", key="bt_jor"):
            if not _permissao_ok("pw_jor"):
                st.error("Seu perfil permite apenas consulta.")
                return
            st.session_state["jor_enviado"] = JOR.mesclar(env or {}, r)
            st.session_state["jor_versao"] = st.session_state.get("jor_versao", 0) + 1
            for k_ in ("jor_per", "jor_dia", "jor_dia_lista", "mm_dia", "jor_prog", "mm_prog"):
                st.session_state.pop(k_, None)
            _recarrega(f"Programas: {M_['data'].nunique()} dias gravados nesta sessão.")

# =================================================================================== relatório em PDF
st.session_state["_graf"] = st.session_state.get("_graf_run", [])
st.session_state["_kpis"] = st.session_state.get("_kpis_run", [])


@_dialogo("Exportar relatório em PDF")
def janela_pdf():
    import relatorio
    ss = st.session_state
    graf, kps = ss.get("_graf", []), ss.get("_kpis", [])
    titulo = st.text_input("Título do relatório", value="Painel de Audiência · TV", key="pdf_titulo")
    st.markdown('<div class="vs">Escolha o que entra no relatório. Os gráficos saem com os filtros que estão na tela agora.</div>',
                unsafe_allow_html=True)
    def _itens(aba, padrao, pref):
        """Caixas de seleção dos cartões e gráficos de uma aba. Devolve (gráficos marcados, cartões marcados)."""
        itens = [g for g in graf if g["aba"] == aba]
        blocos = [k for k in kps if k["aba"] == aba]
        gs, cs = [], []
        if blocos and st.checkbox("Cartões de indicadores", value=padrao, key=f"{pref}_k"):
            for b in blocos:
                cs += b["cartoes"]
        cols = st.columns(2)
        vistos = set()
        for i, g in enumerate(itens):
            if g["chave"] in vistos:
                continue
            vistos.add(g["chave"])
            if cols[i % 2].checkbox(g["titulo"] or g["chave"], value=padrao, key=f"{pref}_g_{g['chave']}"):
                gs.append(g)
        return gs, cs

    st.markdown("**Visão geral**")
    escolhidos, cartoes = _itens("Visão geral", True, "pdf_vg")
    # as outras abas, na mesma ordem da tela (as projeções vão para o fim do relatório)
    chaves_pdf = {"Concorrência": "pdf_cc", "Futebol": "pdf_fu", "Programas": "pdf_pg", "Minuto a minuto": "pdf_mm",
                  "Demográfico": "pdf_dm"}
    for aba_ in [a for a in ABAS if a not in ("Visão geral", "Projeções e metas")]:
        if any(g["aba"] == aba_ for g in graf) or any(k["aba"] == aba_ for k in kps):
            st.markdown(f"**{aba_}**")
            if st.toggle(f"Incluir {aba_.lower()} no relatório", value=False, key=chaves_pdf.get(aba_, f"pdf_{aba_}")):
                g_, c_ = _itens(aba_, True, chaves_pdf.get(aba_, f"pdf_{aba_}") + "_i")
                escolhidos, cartoes = escolhidos + g_, cartoes + c_
    proj_g, proj_c = [], []
    if any(g["aba"] == "Projeções e metas" for g in graf):
        st.markdown("**Projeções e metas**")
        if st.toggle("Incluir as projeções no relatório (entram nas últimas páginas)", value=False, key="pdf_proj"):
            proj_g, proj_c = _itens("Projeções e metas", True, "pdf_pj")
    c = st.columns([1.2, 1.4, 2])
    if c[0].button("Gerar PDF", type="primary", key="pdf_gerar", disabled=not (escolhidos or cartoes or proj_g or proj_c)):
        with st.spinner("Montando o relatório…"):
            ss["_pdf_bytes"] = relatorio.gera_pdf(
                [(g["titulo"], g["sub"], g["fig"]) for g in escolhidos], cartoes=cartoes, titulo=titulo,
                final={"titulo": "Projeções e metas", "cartoes": proj_c,
                       "graficos": [(g["titulo"], g["sub"], g["fig"]) for g in proj_g]} if (proj_g or proj_c) else None,
                subtitulo="Globo · TV Bahia · Faixa 6h às 24h e programas locais · TT Domicílios · Grande Salvador · Kantar IBOPE (Instar)",
                logo_b64=LOGO_B64, filtros=(("DEMONSTRAÇÃO · DADOS FICTÍCIOS · " if PAR.get("demo") else "") + ss.get("_filtros_txt", "")),
                marca="DADOS FICTÍCIOS" if PAR.get("demo") else None,
                fonte="Fonte: Kantar IBOPE (Instar) · relatório gerado pelo Painel de Audiência")
    if ss.get("_pdf_bytes"):
        c[1].download_button("⬇️ Baixar PDF", ss["_pdf_bytes"], file_name=f"painel_tv_{datetime.now():%Y%m%d_%H%M}.pdf",
                             mime="application/pdf", key="pdf_baixar", type="primary")
        c[2].markdown(f'<div class="vs" style="margin-top:8px">{len(escolhidos) + len(proj_g)} gráfico(s) · '
                      f'{len(cartoes) + len(proj_c)} cartão(ões)' + (" · projeções no fim" if (proj_g or proj_c) else "") + '</div>',
                      unsafe_allow_html=True)


@_dialogo("Gráfico ampliado")
def janela_zoom(chave):
    import copy
    st.session_state["_em_dialogo"] = True
    g = next((x for x in st.session_state.get("_graf", []) if x["chave"] == chave), None)
    if g is None:
        st.info("Este gráfico não está mais na tela. Feche a janela e clique de novo no botão do gráfico.")
        st.session_state["_em_dialogo"] = False
        return
    st.markdown(f'<div class="vt" style="font-size:1.05rem">{html_esc(g["titulo"])}</div>'
                + (f'<div class="vs">{html_esc(g["sub"])}</div>' if g["sub"] else ""), unsafe_allow_html=True)
    fig = copy.deepcopy(g["fig"])
    fig.update_layout(height=max(560, (fig.layout.height or 300) * 1.6), margin=dict(l=10, r=20, t=40, b=10))
    nome = re.sub(r"[^a-z0-9]+", "_", g["titulo"].lower())[:40].strip("_") or "grafico"
    st.plotly_chart(fig, key=f"dlg_zoom_{chave}", config={
        "displayModeBar": True, "displaylogo": False,
        "modeBarButtonsToRemove": ["lasso2d", "select2d", "autoScale2d", "toggleSpikelines"],
        "toImageButtonOptions": {"format": "png", "filename": nome, "scale": 2}})
    st.markdown('<div class="vs">Passe o mouse no gráfico: o ícone de câmera, no canto, baixa a imagem em PNG. '
                'Dá para dar zoom arrastando e voltar com um duplo clique.</div>', unsafe_allow_html=True)
    st.session_state["_em_dialogo"] = False


_z = st.session_state.pop("_zoom", None)
if _z:
    janela_zoom(_z)

if st.session_state.get("_abrir_pdf"):
    _usa("pdf")
if st.session_state.pop("_abrir_pdf", False):
    st.session_state.pop("_pdf_bytes", None)
    janela_pdf()

st.session_state["_aba_atual"] = ""          # o que vem depois (rodapé, atualização) não entra no relatório
_rodape = st.container(key="notas")
with _rodape, st.expander("❓ Como usar este painel"):
    st.markdown("""**O que cada aba responde**
- **Visão geral:** como estão a faixa e os programas no último mês. No topo, os **🔔 Alertas** (o que saiu do padrão) e o resumo em frases; depois, a evolução, o desempenho de todos os programas e o histórico do programa em foco.
- **Projeções e metas:** como o ano deve fechar. As **faixas** usam o modelo diário; os **programas**, o modelo mensal. A ficha mostra o que precisa acontecer até dezembro para bater a meta.
- **Concorrência:** a TV Bahia contra as outras emissoras, na faixa e no horário de cada programa: posição, vantagem sobre a 2ª e evolução.
- **Futebol:** audiência e share dos jogos (Série A, Seleção e outros campeonatos), com a concorrência no mesmo horário. Digite um time em **Time** para ver a ficha dele (e o Ba-Vi).

**Botões úteis**
- **Faixa horária de referência** (6h ou 7h às 24h), no topo: vale para o painel inteiro.
- **⤢** no canto de um gráfico: abre o gráfico ampliado, com download em PNG (ícone de câmera).
- **📄 Exportar PDF:** monta o relatório com os gráficos que você escolher.
- **💬 PIPECO** (seta na borda esquerda): pergunte do seu jeito, por exemplo *"o que mudou?"*, *"como está o BATV?"*, *"jogos do Bahia com maior share"*. Em **Como cheguei nisso** aparecem as consultas que ele fez.
- **🧩 Visualizações da tela inicial:** escolha o que aparece na Visão geral.

**Atualizar os dados** (⚙ Atualizar dados; só para quem tem a permissão "atualizar")
- **1 · Rodada da projeção:** a planilha do notebook (mensal `resultado_projecao_*.xlsx` ou diária `projecao_2026_6h24h_diario_*.xlsx`).
- **2 · Dados mensais:** a planilha consolidada do ano ou a exportação do Instar com a coluna "Datas".
- **3 e 4 · Rodadas:** escolher qual rodada aparece ou excluir uma. **5 · Metas do BI:** as metas mensais.
- **7 · Concorrência:** a planilha modelo (Mês, Recorte, Emissora, Rat%, Shr%), baixada no próprio cartão.
- **8 · Futebol:** a exportação do Instar Analytics como vem (abas de Rat% e Shr%). Pode mandar só o período novo.
- **9 · Programas e minuto a minuto:** os arquivos do minuto a minuto como vêm ("JM x BAHIA NO AR - dd.mm.aaaa" ou a prévia) e a qualificação de conteúdo; pode mandar vários de uma vez ou o .zip das pastas. O painel confere a data do nome com a pasta do mês e o dia da semana.

**Programas, Minuto a minuto e Demográfico**
- **Programas:** a semana do telejornal por emissora, as matérias do dia (audiência, ganho ou perda, o que a concorrência exibia), que tipo de matéria segura o público e o desempenho com recordes.
- **Minuto a minuto:** o trilho do dia com a média dos 4 mesmos dias da semana anteriores (tracejado), os intervalos marcados e o que estava no ar.
- **Demográfico:** idade, gênero e classe do público por programa e a afinidade com a média dos telejornais.

**Se algo parecer errado:** um aviso de **"Arquivos de versões diferentes"** no topo indica um arquivo desatualizado no servidor; uma aba com problema mostra o erro dentro dela. Nos dois casos, avise a Pesquisa e Inteligência.""")
with _rodape, st.expander("🧩 Visualizações da tela inicial"):
    st.markdown('<div class="vs">Marque o que deve aparecer na Visão geral. As padrão já vêm marcadas; para tirar uma '
                'visualização, basta desmarcar. A escolha fica no link da página.</div>', unsafe_allow_html=True)
    st.pills("Visualizações", list(VIS_TODAS), selection_mode="multi", default=st.session_state["vis_sel"], key="vis_w",
             format_func=lambda c: ("★ " if c in VIS_PADRAO else "＋ ") + VIS_TODAS[c], on_change=_guarda_vis,
             label_visibility="collapsed")
    if st.button("Voltar ao padrão", key="vis_padrao"):
        st.session_state["vis_sel"] = list(VIS_PADRAO)
        st.session_state.pop("vis_w", None)
        st.query_params.pop("vis", None)
        st.rerun()
    st.markdown('<div class="vs">★ padrão · ＋ visualização extra</div>', unsafe_allow_html=True)
with _rodape, st.expander("⚙ Atualizar dados"):
    pagina_atualizar()


def pagina_uso():
    """Uso dos painéis de TV e rádio nos últimos 30 dias (a partir da tabela painel_uso)."""
    if uso is None:
        st.info("O arquivo painel_uso.py não está no painel: o registro de uso está desligado.")
        return
    import time as _t
    guardado = st.session_state.get("_uso_lido")              # a leitura vale 5 minutos (cada clique não vai ao banco)
    if guardado and _t.time() - guardado[0] < 300:
        d = guardado[1]
    else:
        d = uso.ler(banco, demo=MODO_DEMO)
        st.session_state["_uso_lido"] = (_t.time(), d)
    if d is None:
        st.info("O banco não respondeu a tempo para mostrar o uso agora. O resto do painel não é afetado; tente mais tarde.")
        return
    if d.empty:
        st.info("Ainda não há registros de uso. Eles começam a aparecer conforme as pessoas abrem os painéis.")
        return
    r = uso.resumo(d, 30)
    pp = r["por_painel"]
    ev = r["eventos"]
    tot = lambda e: int(ev[e].sum()) if e in ev.columns else 0                   # noqa: E731
    dif = r["pessoas"] - r["pessoas_antes"]
    var = (f'<span class="{"up" if dif >= 0 else "down"}">{"▲" if dif >= 0 else "▼"} {abs(dif)} pessoa{"s" if abs(dif) != 1 else ""}</span>'
           " vs os 30 dias anteriores") if r["pessoas_antes"] else "primeiro período registrado"
    kpis([("Pessoas nos últimos 30 dias", f"{r['pessoas']}", var, AZUL),
          ("TV · pessoas e sessões", f"{pp.get('tv', {}).get('pessoas', 0)}", f"{pp.get('tv', {}).get('sessoes', 0)} sessões", "#2a78d6"),
          ("Rádio · pessoas e sessões", f"{pp.get('radio', {}).get('pessoas', 0)}", f"{pp.get('radio', {}).get('sessoes', 0)} sessões", "#7b5cff"),
          ("PIPECO e PDFs", f"{tot('pipeco')}", f"perguntas ao PIPECO · {tot('pdf')} PDFs gerados · {tot('envio')} envios de dados", VERDE)])
    c1, c2 = st.columns([1.3, 1])
    with c1, cartao("Pessoas por semana", "pessoas diferentes que abriram cada painel"):
        sem = r["semanas"]
        fig = go.Figure()
        for p_, nome, cor in (("tv", "TV", "#2a78d6"), ("radio", "Rádio", "#7b5cff")):
            if p_ in sem.columns:
                fig.add_scatter(x=[f"{x:%d/%m}" for x in sem.index], y=sem[p_].values, name=nome, mode="lines+markers",
                                line=dict(color=cor, width=2.5), hovertemplate=f"<b>{nome}</b> · semana de %{{x}}: %{{y}} pessoas<extra></extra>")
        layout(fig, 280, legenda=True)
        st.plotly_chart(fig, config=CFG, key="dlg_uso_semanas")
    with c2, cartao("Abas mais abertas", "últimos 30 dias"):
        ab = r["abas"].head(8)
        fig = go.Figure(go.Bar(y=[f"{'TV' if p_ == 'tv' else 'Rádio'} · {a}" for p_, a in ab.index], x=ab.values, orientation="h",
                               marker_color=["#2a78d6" if p_ == "tv" else "#7b5cff" for p_, _ in ab.index],
                               text=[str(v) for v in ab.values], textposition="outside", cliponaxis=False,
                               hovertemplate="%{y}: %{x}<extra></extra>"))
        layout(fig, 60 + 30 * len(ab))
        fig.update_yaxes(autorange="reversed", tickformat="")
        st.plotly_chart(fig, config=CFG, key="dlg_uso_abas")
    c1, c2 = st.columns(2)
    with c1, cartao("Perguntas mais feitas ao PIPECO", "últimos 30 dias"):
        if len(r["perguntas"]):
            st.markdown("<table class='rk'>" + "".join(f"<tr><td>{html_esc(q_)}</td><td class='n'><b>{n_}</b></td></tr>"
                                                         for q_, n_ in r["perguntas"].items()) + "</table>", unsafe_allow_html=True)
        else:
            st.markdown('<div class="vs">Nenhuma pergunta no período.</div>', unsafe_allow_html=True)
    with c2, cartao("Últimos envios de dados", "o que foi atualizado e quando"):
        ue = r["ultimo_envio"]
        if len(ue):
            st.markdown("<table class='rk'>" + "".join(f"<tr><td>{x['quando']:%d/%m %H:%M}</td><td>{'TV' if x['painel'] == 'tv' else 'Rádio'}</td>"
                                                         f"<td>{html_esc(str(x['detalhe']))}</td></tr>" for _, x in ue[::-1].iterrows())
                        + "</table>", unsafe_allow_html=True)
        else:
            st.markdown('<div class="vs">Nenhum envio registrado.</div>', unsafe_allow_html=True)
    st.markdown('<div class="rodape">As pessoas são contadas por um código anônimo (não pelo nome ou e-mail). '
                'Os números juntam os painéis de TV e de rádio, que gravam no mesmo banco.</div>', unsafe_allow_html=True)


if MODO_DEMO or pode_gravar():                                 # só quem atualiza os dados vê o uso
    with _rodape, st.expander("📈 Uso dos painéis"):
        _aba_segura("Uso dos painéis", pagina_uso)


# =================================================================================== PÁGINA 6 · NOTAS
with _rodape, st.expander("ⓘ Notas metodológicas"):
    with cartao("Como ler o painel"):
        st.markdown(f"""
**Audiência (Rat%)** e **share (Shr%)** da Globo (TV Bahia), TT Domicílios, Grande Salvador, Kantar IBOPE (Instar).
A faixa é a **6h às 24h**; os programas usam a média dos dias em que vão ao ar ({", ".join(f"{p}: {d.lower()}" for p, d in tv.DIAS_TXT.items() if p != tv.FAIXA)}).

**Média do ano**: média dos meses ponderada pelo número de exibições de cada mês, a mesma conta do acumulado oficial
(no histórico, a diferença para a linha "ANO" oficial fica em centésimos).

**Chance da meta**: parcela dos cenários simulados em que o fechamento do ano fica na meta ou acima.
Semáforo da meta 100%: **muito provável** ≥ 90% · **provável** 66–90% · **indefinido** 33–66% · **improvável** 10–33% ·
**muito improvável** < 10%.

**Média necessária**: média que os dias que faltam precisam ter para o ano fechar exatamente na meta 100%.
Se ela está dentro da faixa da projeção, a meta está em jogo.
""")
    with cartao("Como a projeção é feita"):
        st.markdown("""
A projeção vem do notebook diário de cada faixa (o painel lê a planilha de resultado que ele exporta):

1. **Dados**: audiência e share **diários** de cada faixa (6h às 24h e 7h às 24h), do Instar; o ano é fechado somando os
   dias já realizados com a projeção dos dias que faltam.
2. **Modelo diário**: regressão dinâmica dia a dia, com dia da semana, feriados, jogos, horário eleitoral e Copa do Mundo.
3. **Combinação**: a projeção de cada mês combina o modelo diário com um modelo mensal da própria faixa (média dos dois).
4. **Validação**: reprojeções do passado com corte no mesmo dia do mês; o erro médio de cada horizonte aparece na aba.
5. **Probabilidade**: simulação de cenários que vira o fechamento do ano, as faixas de 80% e 95% e a chance de cada meta
   (75%, 100% e 120%), com o semáforo de cinco níveis.

Cada faixa tem o seu notebook (`notebooks/Projecao_2026_6h24h_diario.ipynb` e `…7h24h…`); o painel mostra a rodada mais
recente da faixa escolhida no seletor acima das abas.

**Programas** (modelo mensal, notebook `Projecao_2026_mensal_programas.ipynb`): série mensal desde 2020, janela depois da
quebra estrutural de 2022, efeitos de sazonalidade, Copa, horário eleitoral e mudanças de patamar ("degraus"),
combinação de 4 modelos (média de 12 meses, Holt-Winters, nível local e AR(1)), validação em 24 reprojeções do passado
e 200 mil cenários para a chance de cada meta. Semáforo dos programas: **provável** ≥ 80% · **indefinido** 20–80% ·
**improvável** < 20%. A **sensibilidade** refaz a chance mudando uma hipótese de cada vez.
""")
    with cartao("Atualização"):
        st.markdown("""
- **Nova rodada**: faixas, rode o notebook diário e envie `projecao_2026_6h24h_diario_AAAAMMDD.xlsx` (ou `…7h24h…`); programas, rode o notebook mensal e envie `resultado_projecao_*.xlsx`. As duas vão em **⚙ Atualizar dados**, no rodapé; o painel reconhece qual é qual e guarda as anteriores.
- **Dados mensais**: envie a planilha consolidada do ano. Meses novos entram na base; meses revisados substituem os antigos (e a versão anterior fica guardada).
- Tudo o que é enviado aqui fica gravado no banco de dados do painel e registrado na auditoria.
""")


# faixa com a marca, no fim da página (depois de Atualizar dados e Notas), como no painel de rádio
_rodape.markdown(f'<div class="rodape-marca"><img src="data:image/png;base64,{LOGO_B64}" alt="Rede Bahia"><div>'
                 f'<b>Painel de Audiência · TV</b> · Rede Bahia · Pesquisa e Inteligência<br>'
                 f'Fonte: Kantar IBOPE (Instar) · TT Domicílios · Grande Salvador · versão {VERSAO_PAINEL} · Streamlit {st.__version__}'
                 f'</div></div>', unsafe_allow_html=True)


# =================================================================================== ASSISTENTE (mini chat lateral)
# Fase 1: respostas prontas, calculadas com os dados do painel (chat.py), sem IA. A aba com a seta fica na borda
# esquerda da tela; o quadro desliza ao abrir e fechar. Tudo roda num fragmento: conversar não recarrega o painel.
_CHAT_CSS = """
<style>
.st-key-chat_aba {position:fixed !important; left:0; top:44vh; z-index:1000300; width:auto !important;
    transition:left .45s cubic-bezier(.2,.8,.2,1);}
.st-key-chat_aba [data-testid="stElementContainer"]:has(.chat-aberto) {display:none;}
.st-key-chat_aba button {width:34px; min-width:34px; height:48px; min-height:0; padding:0; border-radius:0 12px 12px 0;
    border:1px solid rgba(255,255,255,.18); border-left:none; color:#fff !important;
    background:linear-gradient(160deg, #2a78d6, #7b5cff); box-shadow:0 4px 16px rgba(42,120,214,.45);
    animation:chamar 4s ease-in-out infinite;}
.st-key-chat_aba button p {font-size:22px; font-weight:700; line-height:1; margin:0;}
.st-key-chat_aba button:hover {filter:brightness(1.12); width:40px;}
@keyframes chamar {{ 0%,100% {{box-shadow:0 4px 16px rgba(42,120,214,.45);}} 50% {{box-shadow:0 4px 26px rgba(123,92,255,.75);}} }}
.stApp:has(.chat-aberto) .st-key-chat_aba {left:min(384px, 94vw);}
.stApp:has(.chat-aberto) .st-key-chat_aba button {animation:none;}

.st-key-chat_painel {position:fixed !important; left:12px; top:92px; bottom:16px; z-index:1000250;
    width:min(372px, calc(94vw - 12px)) !important; padding:14px 14px 10px; border-radius:16px; gap:8px !important;
    background:__FUNDO__; border:1px solid __BORDA__; box-shadow:0 18px 50px rgba(0,0,0,.45);
    transform:translateX(calc(-100% - 40px)); visibility:hidden;
    transition:transform .45s cubic-bezier(.2,.8,.2,1), visibility 0s linear .45s;}
.stApp:has(.chat-aberto) .st-key-chat_painel {transform:none; visibility:visible;
    transition:transform .45s cubic-bezier(.2,.8,.2,1), visibility 0s;}
.st-key-chat_painel .chat-cab {display:flex; align-items:center; gap:10px; padding-bottom:8px; border-bottom:1px solid __BORDA__;}
.st-key-chat_painel .chat-ico {width:42px; height:42px; object-fit:contain; flex:none; margin:-6px 0 -4px -4px;
    filter:drop-shadow(0 2px 6px rgba(0,120,255,.35)); animation:aceno 3.2s ease-in-out infinite; transform-origin:50% 90%;}
@keyframes aceno {{ 0%,70%,100% {{transform:rotate(0);}} 78% {{transform:rotate(-7deg);}} 86% {{transform:rotate(5deg);}} 93% {{transform:rotate(-3deg);}} }}
.st-key-chat_painel .chat-tit {font-weight:700; font-size:.92rem; color:__TEXTO__;}
.st-key-chat_painel .chat-tag {font-weight:500; font-size:.7rem; color:__SUAVE__; margin-left:4px;}
.st-key-chat_painel .chat-sub {font-size:.7rem; color:__SUAVE__;}
.st-key-chat_painel [data-testid="stElementContainer"]:has(.chat-msgs) {flex:1 1 0; min-height:0; overflow:hidden;}
.st-key-chat_painel [data-testid="stElementContainer"]:has(.chat-msgs) div:has(.chat-msgs) {height:100%; min-height:0;}
.st-key-chat_painel .chat-msgs {height:100%; overflow-y:auto; overscroll-behavior:contain; padding:4px 6px 4px 2px;
    display:flex; flex-direction:column-reverse; gap:8px; scrollbar-width:thin; scrollbar-color:__BORDA__ transparent;}
.st-key-chat_painel .chat-msgs::-webkit-scrollbar {width:6px;}
.st-key-chat_painel .chat-msgs::-webkit-scrollbar-thumb {background:__BORDA__; border-radius:3px;}
.st-key-chat_sug {width:100% !important; max-width:100%; min-width:0;}
.st-key-chat_sug [data-testid="stButtonGroup"] {width:100%; min-width:0;}
.st-key-chat_sug div:has(> button) {flex-wrap:nowrap !important; overflow-x:auto; padding-bottom:4px; scrollbar-width:thin;}
.st-key-chat_sug button {flex:0 0 auto; white-space:nowrap;}
.st-key-chat_painel .msg {max-width:88%; padding:8px 11px; border-radius:12px; font-size:.8rem; line-height:1.45;
    animation:pop .25s ease-out both;}
.st-key-chat_painel .msg.bot {align-self:flex-start; background:__BOLHA__; color:__TEXTO__; border-top-left-radius:4px;}
.st-key-chat_painel .msg.eu {align-self:flex-end; background:#2a78d6; color:#fff; border-top-right-radius:4px;}
.st-key-chat_painel .msg .it {display:block; padding-left:12px; position:relative; margin-top:3px;}
.st-key-chat_painel .msg .it::before {content:"•"; position:absolute; left:2px; opacity:.7;}
.st-key-chat_painel [data-testid="stPills"] button {font-size:.7rem; padding:2px 9px; min-height:0;}
.st-key-chat_painel [data-testid="stChatInput"] textarea {font-size:.82rem;}
.st-key-chat_painel .msg .tt {display:block; margin:4px 0 2px;}
.st-key-chat_painel .msg-pe {display:flex; flex-wrap:wrap; gap:4px 14px; margin-top:7px;}
.st-key-chat_painel .msg-pe details {font-size:.7rem;}
.st-key-chat_painel .msg-pe details.como {opacity:.8;}
.st-key-chat_painel .msg-pe details[open] {flex-basis:100%;}
.st-key-chat_painel .msg-pe summary {cursor:pointer; color:__SUAVE__; list-style-position:inside;}
.st-key-chat_painel .msg-pe details.graf-det summary {color:#2a78d6; font-weight:600;}
.st-key-chat_painel .g-caixa {margin-top:6px; display:grid; gap:10px;}
.st-key-chat_painel .g-item {background:__CAMPO__; border:1px solid __BORDA__; border-radius:10px; padding:8px 8px 4px;
    animation:pop .3s ease-out both;}
.st-key-chat_painel svg.graf {display:block; width:100%; height:auto; overflow:visible;}
.st-key-chat_painel .msg details.como {margin-top:0;}
.st-key-chat_painel .msg details.como summary {cursor:pointer; color:__SUAVE__;}
.st-key-chat_painel .msg details.como ul {margin:4px 0 0; padding-left:16px;}
.st-key-chat_painel .msg.digitando {display:flex; gap:4px; padding:11px 13px;}
.st-key-chat_painel .msg.digitando i {width:6px; height:6px; border-radius:50%; background:__SUAVE__; animation:pulinho 1s infinite;}
.st-key-chat_painel .msg.digitando i:nth-child(2) {animation-delay:.15s;}
.st-key-chat_painel .msg.digitando i:nth-child(3) {animation-delay:.3s;}
@keyframes pulinho {{ 0%,60%,100% {{transform:none; opacity:.5;}} 30% {{transform:translateY(-4px); opacity:1;}} }}
.st-key-chat_painel .msg .sub {display:block; padding-left:12px; margin-top:2px; opacity:.85; font-size:.76rem;}
.st-key-chat_painel [data-testid="stChatInput"] > div {background:__CAMPO__ !important; border-color:__BORDA__ !important;}
.st-key-chat_painel [data-testid="stChatInput"] textarea {color:__TEXTO__ !important; -webkit-text-fill-color:__TEXTO__;}
.st-key-chat_painel [data-testid="stChatInput"] textarea::placeholder {color:__SUAVE__ !important; -webkit-text-fill-color:__SUAVE__;}
@media (prefers-reduced-motion: reduce) {{ .st-key-chat_painel, .st-key-chat_aba {{transition:none !important;}} }}
</style>
""".replace("{{", "{").replace("}}", "}")
for _k, _v in {"__FUNDO__": "#111a2e" if ESCURO else "#ffffff", "__BORDA__": "#24324f" if ESCURO else "#dfe4ee",
               "__TEXTO__": "#e8edf7" if ESCURO else "#1d2433", "__SUAVE__": "#8f9bb5" if ESCURO else "#6b7385",
               "__BOLHA__": "#1b2742" if ESCURO else "#eef2f9",
               "__CAMPO__": "#0d1526" if ESCURO else "#ffffff"}.items():
    _CHAT_CSS = _CHAT_CSS.replace(_k, _v)
st.markdown(_CHAT_CSS, unsafe_allow_html=True)


def _ler_config(nome):
    try:
        v = st.secrets.get(nome)
    except Exception:                     # sem arquivo de secrets
        v = None
    return v or os.environ.get(nome)


def _config_ia():
    """IA do PIPECO, nesta ordem: TESS (TESS_API_KEY + TESS_AGENTE_ID), Gemini (GEMINI_API_KEY) ou nenhuma (respostas prontas).
    Secrets do Streamlit (demonstração) ou variáveis de ambiente (Labs)."""
    tess = ia_tess.configuracao(_ler_config) if ia_tess is not None else None
    if tess:
        return tess["chave"], ia_tess.rotulo(tess), None, tess
    ler = _ler_config
    return (ler("GEMINI_API_KEY"), ler("GEMINI_MODELO") or getattr(chat, "MODELO_PADRAO", "gemini-3.5-flash"),
            ler("GEMINI_MODELO_RESERVA") or getattr(chat, "MODELO_RESERVA", "gemini-3.5-flash-lite"), None)


CHAT_CHAVE, CHAT_MODELO, CHAT_RESERVA, CHAT_TESS = _config_ia()
CHAT_LIMITE = 30                          # perguntas à IA por sessão (controle de custo)


def _chat_msgs():
    msgs = st.session_state.setdefault("chat_msgs", [{"q": "bot", "t": chat.BOAS_VINDAS}])
    for k, m in enumerate(msgs):          # sessões antigas guardavam tuplas
        if isinstance(m, tuple):
            msgs[k] = {"q": m[0], "t": m[1]}
    return msgs


def _chat_alterna():
    st.session_state["chat_aberto"] = not st.session_state.get("chat_aberto", False)


def _chat_pergunta(txt):
    """Só registra a pergunta; a resposta é calculada no fragmento (assim aparece o "digitando…")."""
    txt = (txt or "").strip()[:500]
    if txt and not st.session_state.get("chat_pendente"):
        _chat_msgs().append({"q": "eu", "t": txt})
        st.session_state["chat_pendente"] = txt


def _chat_digitou():
    _chat_pergunta(st.session_state.get("chat_txt"))


def _chat_sugestao():
    v = st.session_state.get("chat_sug")
    st.session_state["chat_sug"] = None
    _chat_pergunta(v)


def _chat_fonte():
    try:
        diarias = carregar_diarias(_assinatura_diarias())[0]
    except Exception:
        diarias = {}
    return chat.Fonte(BASE, R, diarias, demo=MODO_DEMO, conc=CONC, fut=FUT)


def _chat_responde(txt):
    _usa("pipeco", txt)
    msgs = _chat_msgs()
    usadas = st.session_state.get("chat_usadas", 0)
    if CHAT_CHAVE and usadas < CHAT_LIMITE:
        historico = [(m["q"], m["t"]) for m in msgs[1:-1] if m.get("modo") != "erro"]
        try:
            if CHAT_TESS:
                fonte = _chat_fonte()
                resp, consultas, usado = ia_tess.perguntar(txt, fonte, CHAT_TESS, chat.instrucoes(fonte), chat.FERRAMENTAS,
                                                           chat.executar, historico)
            else:
                resp, consultas, usado = chat.perguntar_ia(txt, _chat_fonte(), CHAT_CHAVE, CHAT_MODELO, historico,
                                                            reserva=CHAT_RESERVA)
            st.session_state["chat_usadas"] = usadas + 1
            registra("assistente.pergunta", recurso_tipo="assistente", detalhe=f"{len(consultas)} consultas · {usado}")
            try:
                graf = chat.graficos(consultas, cores=COR_PROG)
            except Exception:             # gráfico é opcional: nunca derruba a resposta
                graf = []
            return {"q": "bot", "t": resp, "consultas": consultas, "modo": "ia", "modelo": usado, "graficos": graf}
        except Exception as ex:           # API fora, chave errada, limite do plano…: cai nas respostas prontas
            aviso = f"*(A IA não respondeu agora: {ex.__class__.__name__}. Resposta automática:)*\n"
            return {"q": "bot", "t": aviso + chat.responder(txt, BASE, R, conc=CONC, fut=FUT), "modo": "erro"}
    extra = (f"*(Limite de {CHAT_LIMITE} perguntas à IA nesta sessão. Resposta automática:)*\n" if CHAT_CHAVE else "")
    try:
        return {"q": "bot", "t": extra + chat.responder(txt, BASE, R, conc=CONC, fut=FUT), "modo": "pronta"}
    except Exception:
        return {"q": "bot", "t": "Tive um problema para calcular essa resposta. Tente perguntar de outro jeito.", "modo": "erro"}


def _bolha(m):
    corpo = chat.para_html(m["t"])
    if m.get("modo") == "ia":
        itens = "".join(f"<li>{html_escape(chat.descreve_consulta(c))}</li>" for c in m.get("consultas") or []) or \
            "<li>nenhuma consulta: resposta sem números do painel</li>"
        reserva = m.get("modelo") and m.get("modelo") != CHAT_MODELO
        modelo = f'<li class="mod">respondido por {html_escape(m.get("modelo") or CHAT_MODELO)}' + \
                 (" (reserva: o principal estava indisponível)" if reserva else "") + "</li>"
        graf = "".join(f'<div class="g-item">{g}</div>' for g in m.get("graficos") or [])
        corpo += ('<div class="msg-pe">'
                  + (f'<details class="graf-det"><summary>📊 Ver gráfico</summary><div class="g-caixa">{graf}</div></details>' if graf else "")
                  + f'<details class="como"><summary>Como cheguei nisso</summary><ul>{itens}{modelo}</ul></details></div>')
    return f'<div class="msg {m["q"]}">{corpo}</div>'


SUGESTOES_IA = ["O que mudou?", "Destaques do último mês", "Como foi o share dos jogos do Bahia?", "Em que horário a TV Bahia tem a menor vantagem?", "Quais programas correm risco de não bater a meta?",
                "Como o BATV evoluiu em 2026?", "Compare o Jornal da Manhã com 2025", "Projeção da faixa 6h às 24h"]


@st.fragment
def assistente():
    aberto = st.session_state.get("chat_aberto", False)
    with st.container(key="chat_aba"):
        st.button("‹" if aberto else "›", key="chat_botao", on_click=_chat_alterna)
        if aberto:
            st.markdown('<span class="chat-aberto"></span>', unsafe_allow_html=True)
    with st.container(key="chat_painel"):
        msgs = _chat_msgs()
        pendente = st.session_state.get("chat_pendente")
        st.markdown(f'''<div class="chat-cab"><img class="chat-ico" src="data:image/png;base64,{chat.PIPECO_PNG}" alt="PIPECO">
<div class="chat-tit">PIPECO <span class="chat-tag">assistente do painel</span></div></div>''', unsafe_allow_html=True)
        espera = '<div class="msg bot digitando"><i></i><i></i><i></i></div>' if pendente else ""
        caixa = st.empty()
        caixa.markdown(f'<div class="chat-msgs">{espera}{"".join(_bolha(m) for m in reversed(msgs))}</div>', unsafe_allow_html=True)
        st.pills("Sugestões", SUGESTOES_IA if CHAT_CHAVE else chat.SUGESTOES, key="chat_sug", on_change=_chat_sugestao,
                 label_visibility="collapsed")
        st.chat_input("Pergunte sobre a audiência…", key="chat_txt", on_submit=_chat_digitou, max_chars=500,
                      disabled=bool(pendente))
        if pendente:
            msgs.append(_chat_responde(pendente))
            del msgs[1:-40]               # guarda só as últimas mensagens da sessão
            st.session_state["chat_pendente"] = None
            try:
                st.rerun(scope="fragment")            # atualiza só o quadro do chat
            except StreamlitAPIException:            # a resposta chegou durante uma recarga do painel inteiro
                st.rerun()


try:
    assistente()
except Exception as _ex:                       # o PIPECO nunca some em silêncio: se falhar, avisa no canto da tela
    if type(_ex).__name__ in ("StopException", "RerunException"):
        raise
    st.markdown(f'<div style="position:fixed; left:8px; bottom:12px; z-index:1000300; max-width:340px; font-size:.72rem; '
                f'background:#5c1a1a; color:#fff; padding:8px 10px; border-radius:10px">PIPECO indisponível '
                f'({html_esc(_ex.__class__.__name__)}: {html_esc(str(_ex)[:140])}). Versão {html_esc(VERSAO_PAINEL)}.</div>',
                unsafe_allow_html=True)
