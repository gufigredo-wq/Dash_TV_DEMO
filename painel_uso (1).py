"""Uso dos painéis (TV e rádio): registro de eventos simples e a página "📈 Uso dos painéis".

Eventos: sessao (abriu o painel), aba (abriu uma aba), pdf (gerou o relatório), pipeco (fez uma pergunta), envio (enviou dados).
O usuário é guardado como um código anônimo (resumo do e-mail): a página mostra quantas pessoas usam, não quem.
Com o banco ligado, os eventos vão para a tabela painel_uso (o mesmo arquivo nos dois painéis; criada sozinha quando o
banco permite). Na demonstração ficam num CSV local. Se nada disso for possível, o registro fica desligado em silêncio:
registrar uso nunca pode atrapalhar o painel.
"""
import hashlib
import os
import threading
import uuid
from datetime import datetime, timedelta

import pandas as pd

VERSAO_MODULO = "29/11/2026"           # o streamlit_app.py confere: arquivos da mesma entrega têm a mesma versão
COLUNAS = ["id", "quando", "painel", "usuario", "evento", "detalhe"]
ARQ_DEMO = os.path.join("dados", "painel_uso.csv")
DESLIGADO = os.environ.get("PAINEL_SEM_USO") == "1"     # interruptor de emergência (variável de ambiente, sem publicar código)


def em_segundo_plano(func, *a, **k):
    """Roda sem a tela esperar (thread de fundo). Para operações de banco que nunca podem travar a abertura do painel."""
    t = threading.Thread(target=lambda: _silencioso(func, *a, **k), daemon=True)
    t.start()
    return t


def com_tempo_limite(func, segundos, padrao, *a, **k):
    """Espera no máximo `segundos`; se o banco demorar mais, devolve `padrao` e a operação segue sozinha no fundo."""
    res = {}
    t = threading.Thread(target=lambda: res.setdefault("v", _silencioso(func, *a, **k)), daemon=True)
    t.start()
    t.join(segundos)
    return res.get("v", padrao) if not t.is_alive() else padrao


_FALHOU_EM = None                      # quando o banco deixou de responder à leitura do uso (por servidor)
_TENTOU_CRIAR = set()                  # por servidor: a criação de tabelas é tentada uma vez só, não a cada pessoa


def criar_tabelas_uma_vez(banco, nomes, segundos=5):
    """Cria as tabelas que faltam, no máximo `segundos`, e só na primeira vez neste servidor. Devolve as criadas,
    [] se nada faltava, ou None se o banco não respondeu a tempo (a tentativa segue no fundo)."""
    chave = tuple(nomes)
    if chave in _TENTOU_CRIAR:
        return []
    _TENTOU_CRIAR.add(chave)
    return com_tempo_limite(banco.criar_se_faltar, segundos, None, list(nomes))


def _silencioso(func, *a, **k):
    try:
        return func(*a, **k)
    except Exception:
        return None


EVENTOS = {"sessao": "Sessões", "aba": "Abas abertas", "pdf": "PDFs gerados", "pipeco": "Perguntas ao PIPECO", "envio": "Envios de dados"}


def codigo_usuario(email):
    """E-mail -> código anônimo estável (o mesmo e-mail sempre gera o mesmo código; não dá para voltar ao e-mail)."""
    if not email:
        return "anonimo"
    return hashlib.sha256(("painel-audiencia:" + str(email).strip().lower()).encode()).hexdigest()[:16]


def registrar(banco, painel, email, evento, detalhe="", demo=False, esperar=False):
    """Grava um evento em segundo plano (a tela não espera o banco). Nunca levanta exceção."""
    if DESLIGADO:
        return False
    if not esperar and not demo and callable(getattr(banco, "ativo", None)) and _silencioso(banco.ativo):   # banco: em segundo plano
        em_segundo_plano(registrar, banco, painel, email, evento, detalhe, demo, True)
        return True
    try:
        linha = pd.DataFrame([{"id": uuid.uuid4().hex, "quando": datetime.now().replace(microsecond=0), "painel": painel,
                               "usuario": codigo_usuario(email), "evento": evento, "detalhe": str(detalhe or "")[:200]}])
        if banco is not None and not demo and banco.ativo():
            banco.gravar("painel_uso", linha)
        else:
            os.makedirs(os.path.dirname(ARQ_DEMO), exist_ok=True)
            linha.to_csv(ARQ_DEMO, mode="a", index=False, header=not os.path.exists(ARQ_DEMO))
        return True
    except Exception:
        return False


def ler(banco, demo=False, segundos=4):
    """Lê os eventos; com o banco, espera no máximo `segundos` (devolve None se o banco não respondeu a tempo)."""
    if DESLIGADO:
        return pd.DataFrame(columns=COLUNAS)
    global _FALHOU_EM
    if banco is not None and not demo and banco.ativo():
        if _FALHOU_EM and (datetime.now() - _FALHOU_EM).total_seconds() < 300:
            return None                     # o banco não respondeu há pouco: nem tenta de novo (vale para todos neste servidor)
        d = com_tempo_limite(_ler, segundos, None, banco, demo)
        _FALHOU_EM = datetime.now() if d is None else None
        return d
    return _ler(banco, demo)


def _ler(banco, demo=False):
    try:
        if banco is not None and not demo and banco.ativo():
            d = banco.ler("painel_uso")
        elif os.path.exists(ARQ_DEMO):
            d = pd.read_csv(ARQ_DEMO)
        else:
            d = pd.DataFrame(columns=COLUNAS)
        d = d.reindex(columns=COLUNAS)
        d["quando"] = pd.to_datetime(d["quando"], errors="coerce")
        return d.dropna(subset=["quando"])
    except Exception:
        return pd.DataFrame(columns=COLUNAS)


def resumo(d, dias=30, agora=None):
    """Números da página de uso para os últimos `dias` (e a comparação com o período anterior)."""
    agora = agora or datetime.now()
    ini, ini_ant = agora - timedelta(days=dias), agora - timedelta(days=2 * dias)
    atual = d[d["quando"] >= ini]
    ant = d[(d["quando"] >= ini_ant) & (d["quando"] < ini)]
    por_painel = {}
    for p, g in atual.groupby("painel"):
        por_painel[p] = {"pessoas": g["usuario"].nunique(), "sessoes": int((g["evento"] == "sessao").sum()),
                         "pessoas_antes": ant[ant["painel"] == p]["usuario"].nunique()}
    abas = atual[atual["evento"] == "aba"].groupby(["painel", "detalhe"]).size().sort_values(ascending=False)
    perguntas = atual[atual["evento"] == "pipeco"]["detalhe"].str.strip().str.lower().value_counts().head(10)
    semanas = (d[d["evento"] == "sessao"].assign(semana=lambda x: x["quando"].dt.to_period("W").dt.start_time)
               .groupby(["semana", "painel"])["usuario"].nunique().unstack(fill_value=0).sort_index().tail(12))
    eventos = atual.groupby(["painel", "evento"]).size().unstack(fill_value=0)
    return {"pessoas": atual["usuario"].nunique(), "pessoas_antes": ant["usuario"].nunique(), "por_painel": por_painel,
            "abas": abas, "perguntas": perguntas, "semanas": semanas, "eventos": eventos,
            "ultimo_envio": d[d["evento"] == "envio"].sort_values("quando").tail(5)}


def gera_demo(dias=90, seed=7):
    """Uso FICTÍCIO para a demonstração (umas 15 pessoas, mais uso no meio da semana e perto das reuniões)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    pessoas = [codigo_usuario(f"pessoa{k}@redebahia.com.br") for k in range(16)]
    abas_tv = ["Visão geral", "Projeções e metas", "Concorrência", "Futebol"]
    abas_radio = ["Visão geral", "Projeções e cenários", "Demográfico"]
    perguntas = ["como está o BATV?", "jogos do Bahia com maior audiência", "qual a chance de bater a meta?",
                 "em que horário a TV Bahia tem a menor vantagem?", "como foi o último mês?", "quem mais cresceu?"]
    linhas, hoje = [], datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    for dia in range(dias, -1, -1):
        data = hoje - timedelta(days=dia)
        if data.weekday() >= 5 and rng.random() < .8:
            continue
        for p in rng.choice(pessoas, size=int(rng.integers(2, 8)), replace=False):
            painel = "tv" if rng.random() < .62 else "radio"
            t = data + timedelta(minutes=int(rng.integers(0, 540)))
            linhas.append((t, painel, p, "sessao", ""))
            for _ in range(int(rng.integers(1, 4))):
                linhas.append((t + timedelta(minutes=1), painel, p, "aba", str(rng.choice(abas_tv if painel == "tv" else abas_radio))))
            if rng.random() < .25:
                linhas.append((t + timedelta(minutes=3), painel, p, "pipeco", str(rng.choice(perguntas))))
            if rng.random() < .08:
                linhas.append((t + timedelta(minutes=5), painel, p, "pdf", ""))
        if data.day in (3, 18):
            linhas.append((data + timedelta(hours=2), "tv", pessoas[0], "envio", "dados mensais"))
    d = pd.DataFrame(linhas, columns=["quando", "painel", "usuario", "evento", "detalhe"])
    d.insert(0, "id", [uuid.uuid4().hex for _ in range(len(d))])
    return d.reindex(columns=COLUNAS)
