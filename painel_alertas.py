"""Alertas automáticos do painel de TV: o que saiu do padrão nos dados mais recentes.

Recalculados a cada abertura, com o que o painel já tem (nada é gravado):
1. Audiência: a variação vs o mesmo mês do ano anterior, comparada com a variação "normal" dos 12 meses anteriores (z ≥ 2).
2. Metas: a chance da meta 100% mudou 15 p.p. ou mais entre a rodada anterior e a atual, ou o semáforo mudou.
3. Concorrência: a vantagem da TV Bahia sobre a 2ª colocada encolheu 3 pontos ou mais vs a média dos 6 meses anteriores,
   ou a liderança foi perdida num horário.
4. Futebol: transmissões recentes muito acima ou abaixo do esperado para jogos parecidos (mesma competição,
   transmissora e horário, no ano anterior ao jogo).
Cada alerta: {"tipo", "nivel" ("alto"/"medio"), "sinal" ("alta"/"queda"/"muda"), "texto" (HTML simples), "peso"}.
"""
import html

import numpy as np
import pandas as pd

VERSAO_MODULO = "29/11/2026"           # o streamlit_app.py confere: arquivos da mesma entrega têm a mesma versão
MESES = "jan fev mar abr mai jun jul ago set out nov dez".split()
TIPOS = {"audiencia": "Audiência", "metas": "Metas", "concorrencia": "Concorrência", "futebol": "Futebol"}


def _m(d):
    d = pd.Timestamp(d)
    return f"{MESES[d.month - 1]}/{str(d.year)[2:]}"


def _br(v, c=2):
    return f"{v:,.{c}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _sinal(v, c=2):
    return ("+" if v > 0 else "") + _br(v, c)


def _e(t):
    return html.escape(str(t))


def audiencia(base, nomes=None, z_min=2.0):
    """Faixas e programas cujo último mês variou (vs o ano anterior) muito mais do que o normal."""
    out = []
    b = base.copy()
    b["mes"] = pd.to_datetime(b["mes"])
    for (prog, met), g in b.groupby(["programa", "metrica"]):
        s = g.set_index("mes")["valor"].dropna().sort_index()
        s = s[~s.index.duplicated(keep="last")]
        yoy = (s - s.shift(12, freq="MS").reindex(s.index)).dropna()
        if len(yoy) < 9:
            continue
        ult, hist = yoy.iloc[-1], yoy.iloc[-13:-1]
        dp = hist.std()
        if not dp or np.isnan(dp):
            continue
        z = (ult - hist.mean()) / dp
        if abs(z) < z_min:
            continue
        un = "pt" if met == "Audiência" else "p.p."
        nome = (nomes or {}).get(prog, prog)
        out.append({"tipo": "audiencia", "nivel": "alto" if abs(z) >= 3 else "medio", "sinal": "alta" if z > 0 else "queda",
                    "peso": abs(z), "texto": f"<b>{_e(nome)}</b> · {met.lower()} em {_m(yoy.index[-1])}: "
                    f"<b>{_sinal(ult)} {un}</b> vs o ano anterior, fora do normal dos últimos 12 meses "
                    f"(em geral, {_sinal(hist.mean())} {un})."})
    return out


def metas(vs, nomes=None, dp_min=15.0):
    """Chances de meta que mudaram muito entre as rodadas (tabela 'vs' da planilha da rodada)."""
    if vs is None or len(vs) == 0:
        return []
    out = []
    for (prog, met), r in vs.iterrows():
        dp = r.get("dp")
        mudou = str(r.get("mudou") or "").upper() == "MUDOU"
        if dp is None or pd.isna(dp) or (abs(dp) < dp_min and not mudou):
            continue
        nome = (nomes or {}).get(prog, prog)
        txt = (f"<b>{_e(nome)}</b> · chance da meta 100% de {met.lower()} foi de {_br(r['p_ant'] * 100, 0)}% para "
               f"<b>{_br(r['p'] * 100, 0)}%</b>")
        if mudou:
            txt += f": passou de {_e(r['sem_ant']).lower()} para <b>{_e(r['sem']).lower()}</b>"
        out.append({"tipo": "metas", "nivel": "alto" if mudou else "medio", "sinal": "alta" if dp > 0 else "queda",
                    "peso": abs(dp) / 10 + (2 if mudou else 0), "texto": txt + "."})
    return out


def concorrencia(conc, tvb="TV Bahia (Globo)", outras="Outras emissoras", queda_min=3.0):
    """Horários em que a vantagem da TV Bahia encolheu muito ou em que ela perdeu a liderança (share).
    Calculado de uma vez por horário (tabela recorte × mês × emissora), para ficar rápido com anos de dados."""
    if conc is None or len(conc) == 0:
        return []
    c = conc.copy()
    c["mes"] = pd.to_datetime(c["mes"])
    tab = c.pivot_table(index=["recorte", "mes"], columns="emissora", values="shr", aggfunc="last")
    if tvb not in tab.columns:
        return []
    out = []
    for rec, g in tab.groupby(level=0):
        g = g.droplevel(0).sort_index()
        riv = g.drop(columns=[tvb, outras], errors="ignore")
        ok = g[tvb].notna() & riv.notna().any(axis=1)
        if ok.sum() < 4:
            continue
        g, riv = g[ok], riv[ok]
        van = g[tvb] - riv.max(axis=1)
        quem = riv.idxmax(axis=1)
        ult = van.index[-1]
        v_ult, ant = van.iloc[-1], van.iloc[-7:-1].mean()
        onde = rec if rec in ("6h às 24h", "7h às 24h") else f"horário do {rec}"
        if v_ult < 0 and van.iloc[-2] >= 0:
            out.append({"tipo": "concorrencia", "nivel": "alto", "sinal": "queda", "peso": 5 + abs(v_ult),
                        "texto": f"A TV Bahia <b>perdeu a liderança</b> no {_e(onde)} em {_m(ult)}: "
                                 f"{_br(abs(v_ult))} p.p. de share atrás da <b>{_e(quem.iloc[-1])}</b>."})
        elif v_ult - ant <= -queda_min:
            out.append({"tipo": "concorrencia", "nivel": "medio", "sinal": "queda", "peso": abs(v_ult - ant),
                        "texto": f"No {_e(onde)}, a vantagem da TV Bahia sobre a {_e(quem.iloc[-1])} caiu para <b>{_sinal(v_ult)} p.p.</b> "
                                 f"em {_m(ult)} (média dos 6 meses anteriores: {_sinal(ant)} p.p.)."})
    return out


def futebol(jogos, dias=60, z_min=2.0, agora=None):
    """Transmissões dos últimos `dias` muito acima ou abaixo do esperado para jogos parecidos."""
    if jogos is None or len(jogos) == 0:
        return []
    j = jogos.copy()
    j["data"] = pd.to_datetime(j["data"])
    j["faixa_h"] = j["hora_inicio"].astype(str).str[:2].astype(int).map(lambda h: "manhã" if h < 12 else "tarde" if h < 19 else "noite")
    fim = pd.Timestamp(agora) if agora is not None else j["data"].max()
    recentes = j[j["data"] > fim - pd.Timedelta(days=dias)]
    out = []
    for _, r in recentes.iterrows():
        par = j[(j["competicao"] == r["competicao"]) & (j["transmissora"] == r["transmissora"]) & (j["faixa_h"] == r["faixa_h"])
                & (j["data"] < r["data"]) & (j["data"] >= r["data"] - pd.Timedelta(days=365))]
        if len(par) < 5 or not par["valor"].std():
            continue
        z = (r["valor"] - par["valor"].mean()) / par["valor"].std()
        if abs(z) < z_min:
            continue
        partida = " × ".join(p.strip().title() for p in str(r["partida"]).upper().split(" X "))
        out.append({"tipo": "futebol", "nivel": "alto" if abs(z) >= 3 else "medio", "sinal": "alta" if z > 0 else "queda",
                    "peso": abs(z), "texto": f"<b>{_e(partida)}</b> ({pd.Timestamp(r['data']):%d/%m}, {_e(r['transmissora'])}) "
                    f"marcou <b>{_br(r['valor'])}</b>, {_br(abs(r['valor'] - par['valor'].mean()))} "
                    f"{'acima' if z > 0 else 'abaixo'} do esperado para jogos parecidos ({_br(par['valor'].mean())})."})
    return out


def todos(base=None, vs=None, conc=None, jogos=None, nomes=None):
    lista = audiencia(base, nomes) if base is not None else []
    lista += metas(vs, nomes) + concorrencia(conc) + futebol(jogos)
    ordem = {"alto": 0, "medio": 1}
    return sorted(lista, key=lambda a: (ordem[a["nivel"]], -a["peso"]))
