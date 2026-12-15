"""PAINEL DE TV · jornalismo_tv.py — este arquivo vai SOMENTE no repositório do painel de TV.

Jornalismo: minuto a minuto dos telejornais, o que estava no ar em cada emissora, qualificação das matérias e perfil do
público. Lê os arquivos como vêm:

  * consolidado  "JM x BAHIA NO AR - 05.01.2026.xlsx": uma linha por minuto, Aud e Shr% de cada emissora + TLE e, à
                 direita, o que estava no ar ("MATÉRIA - 6H12 ÀS 6H19") no programa e nas concorrentes
  * prévia       "PRÉVIA JM 05.01.2026.xlsx": duas linhas por minuto (audiência; share em fração) e a média no fim
  * qualificação "QUALIFICAÇÃO DE CONTEÚDO.xlsx": matérias com categoria, factual/não factual e região
  * .zip         com qualquer um desses (as pastas de mês ajudam a conferir a data)

Formato interno (longo):
  MIN   data, programa, tipo (consolidado/prévia), minuto ("06:12"), emissora, aud, shr
  NOAR  data, programa, emissora, titulo, ini, fim, item (matéria/escalada/intervalo/outro)
  QUAL  data, programa, ini, fim, titulo, categoria, subcategoria, regiao
  PERF  data, programa, grupo (Idade/Gênero/Classe), segmento, pct  ·  IND  data, programa, aud_ind

Na DEMONSTRAÇÃO, `ficticio()` gera tudo com números e títulos INVENTADOS, no mesmo formato.
"""
import io
import os
import re
import unicodedata
import zipfile

import numpy as np
import pandas as pd

VERSAO_MODULO = "15/12/2026"

TVB = "TV Bahia"
TLE = "TLE"
# nomes das colunas do Instar -> nomes do painel
EMISSORAS = {"RECORD TV ITAPOAN": "Record", "RECORD": "Record", "REC": "Record", "ARATU (SBT)": "Aratu", "ARATU": "Aratu",
             "SBT": "Aratu", "TV BAND": "Band", "BAND": "Band", "BAN": "Band", "OCA": "OCA", "CANAIS PAGOS": "Canais Pagos",
             "NI CONTEUDO": "NI Conteúdo", "NIC": "NI Conteúdo", "NI FALHA": "NI Falha", "TLE": TLE, "GLO": TVB, "GLOBO": TVB}
AGREGADOS = ["OCA", "Canais Pagos", "NI Conteúdo", "NI Falha", TLE]       # não são emissoras: ficam fora das vantagens
PROGRAMAS = {"JM": "Jornal da Manhã", "JORNAL DA MANHA": "Jornal da Manhã", "BMD": "Bahia Meio Dia", "BAHIA MEIO DIA": "Bahia Meio Dia",
             "BATV": "BATV"}
LETRA_DIA = {0: "S", 1: "T", 2: "Q", 3: "Q", 4: "S", 5: "S", 6: "D"}       # letra que o Instar põe depois da hora: "06:00 (S)"
MESES = {"JANEIRO": 1, "FEVEREIRO": 2, "MARCO": 3, "ABRIL": 4, "MAIO": 5, "JUNHO": 6, "JULHO": 7, "AGOSTO": 8, "SETEMBRO": 9,
         "OUTUBRO": 10, "NOVEMBRO": 11, "DEZEMBRO": 12}
COLS_MIN = ["data", "programa", "tipo", "minuto", "emissora", "aud", "shr"]
COLS_NOAR = ["data", "programa", "emissora", "titulo", "ini", "fim", "item"]
COLS_QUAL = ["data", "programa", "ini", "fim", "titulo", "categoria", "subcategoria", "regiao"]


def norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t).strip()


def _min(t):
    """'06:12' / '06:12:00' / '   06:00 (S)' / time -> '06:12' (None se não for horário)."""
    if hasattr(t, "hour") and hasattr(t, "minute"):
        return f"{t.hour:02d}:{t.minute:02d}"
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(t or ""))
    return f"{int(m[1]):02d}:{m[2]}" if m else None


def _hm(t):
    """'6H12' / '6H' / '06:12' -> '06:12'."""
    m = re.match(r"^\s*(\d{1,2})\s*[H:]\s*(\d{0,2})", str(t or ""), re.I)
    return f"{int(m[1]):02d}:{int(m[2] or 0):02d}" if m else None


def _mais(hm, n=1):
    h, m = map(int, hm.split(":"))
    t = h * 60 + m + n
    return f"{t // 60:02d}:{t % 60:02d}"


def _num(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return np.nan
    s = str(v).strip()
    if s in ("", "-", "–", "NA"):
        return np.nan
    try:
        return float(s.replace(",", ".")) if isinstance(v, str) else float(v)
    except ValueError:
        return np.nan


def _item(titulo):
    n = norm(titulo)
    if n.startswith("INTERVALO"):
        return "intervalo"
    if n.startswith("ESCALADA"):
        return "escalada"
    if n.startswith(("GIRO DE CAMERA", "ENCERRAMENTO", "ABERTURA", "PREVISAO DO TEMPO")):
        return "outro"
    return "matéria"


def separa_titulo(txt):
    """'MATÉRIA X - 6H12 ÀS 6H19' -> ('MATÉRIA X', '06:12', '06:19'); sem horário -> (texto, None, None)."""
    s = re.sub(r"\s+", " ", str(txt or "")).strip()
    m = re.search(r"\s*-\s*(\d{1,2}\s*H\s*\d{0,2})(?:\s*(?:ÀS|AS|àS|às|A|-)\s*(\d{1,2}\s*H\s*\d{0,2}))?\s*$", s, re.I)
    if not m:
        return s, None, None
    return s[:m.start()].strip(" -"), _hm(m[1]), _hm(m[2]) if m[2] else None


# ============================================================================================ data do arquivo
def _data_nome(nome):
    m = re.search(r"(\d{2})[.\-_/](\d{2})[.\-_/](\d{2,4})", os.path.basename(str(nome)))
    if not m:
        return None
    ano = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    try:
        return pd.Timestamp(ano, int(m[2]), int(m[1]))
    except ValueError:
        return None


def _mes_pasta(nome):
    for parte in re.split(r"[\\/]", str(nome))[:-1]:
        n = norm(parte)
        for mes, i in MESES.items():
            if re.search(rf"\b{mes}\b", n):
                return i
    return None


def data_do_arquivo(nome, letra=None):
    """Data pelo nome do arquivo, conferida com a pasta do mês (dentro do zip) e com a letra do dia ("06:00 (S)").
    Devolve (data, aviso). Se o nome e a pasta discordam e o mês da pasta combina com a letra, vale a pasta."""
    d = _data_nome(nome)
    if d is None:
        return None, f"{os.path.basename(str(nome))}: não encontrei a data no nome (ex.: 05.01.2026)"
    mes = _mes_pasta(nome)
    combina = lambda x: letra is None or LETRA_DIA[x.dayofweek] == letra    # noqa: E731
    if mes and mes != d.month:
        try:
            alt = pd.Timestamp(d.year, mes, d.day)
        except ValueError:
            alt = None
        if alt is not None and combina(alt):
            return alt, (f"{os.path.basename(str(nome))}: o nome diz {d:%d/%m/%Y}, mas o arquivo está na pasta de "
                         f"{list(MESES)[mes - 1].capitalize()} e o dia da semana confere com {alt:%d/%m/%Y}. Gravado como {alt:%d/%m/%Y}.")
        return d, f"{os.path.basename(str(nome))}: o nome diz {d:%d/%m/%Y}, mas o arquivo está em outra pasta de mês. Confira."
    if not combina(d):
        # não grava no dia errado: o arquivo fica de fora e o aviso sugere as datas que combinam com o dia da semana
        prov = []
        for k in (1, -1, 2, -2):
            try:
                alt = (d + pd.DateOffset(months=k)).replace(day=d.day)
            except ValueError:
                continue
            if combina(alt):
                prov.append(f"{alt:%d/%m/%Y}")
        return None, (f"{os.path.basename(str(nome))}: ficou de fora. O dia da semana dentro do arquivo ({letra}) não confere com "
                      f"{d:%d/%m/%Y}" + (f" (provavelmente é {' ou '.join(prov[:2])})" if prov else "")
                      + ". Corrija a data no nome do arquivo e envie de novo.")
    return d, None


# ============================================================================================ leitores
def _planilha(arq):
    if hasattr(arq, "seek"):
        arq.seek(0)
    x = pd.read_excel(arq, sheet_name=None, header=None, dtype=object)
    if hasattr(arq, "seek"):
        arq.seek(0)
    return x


def _programa(txt, nome=""):
    for chave, p in PROGRAMAS.items():
        if norm(txt) == chave or norm(txt).startswith(chave):
            return p
    n = norm(os.path.basename(str(nome)))
    for chave, p in PROGRAMAS.items():
        if re.search(rf"\b{chave}\b", n):
            return p
    return None


def tipo_arquivo(arq, nome=None):
    """'consolidado', 'prévia', 'qualificação' ou None."""
    nome = nome or getattr(arq, "name", "")
    try:
        abas = _planilha(arq)
    except Exception:
        return None
    for aba, raw in abas.items():
        cab = " | ".join(norm(c) for c in raw.head(3).values.ravel() if pd.notna(c))
        if "CATEGORIA" in cab and "MATERIA" in cab:
            return "qualificação"
        if "MINUTO A MINUTO" in cab and re.search(r"\bGLO\b", cab):
            return "prévia"
        if re.search(r"\bAUD\b", cab) and "SHR" in cab and "TLE" in cab:
            return "consolidado"
    return None


def ler_consolidado(arq, nome=None):
    """Arquivo consolidado de um dia. Devolve (MIN, NOAR, avisos)."""
    nome = nome or getattr(arq, "name", "")
    raw = next(iter(_planilha(arq).values()))
    cab, sub = list(raw.iloc[0]), list(raw.iloc[1])
    programa = _programa(cab[1], nome) or "Jornal da Manhã"
    # colunas de números: emissora na linha 0, Aud/Shr% na linha 1
    cols, atual = {}, None
    for j in range(1, len(cab)):
        if pd.notna(cab[j]) and norm(sub[j]) in ("AUD", "SHR%", "SHR"):
            atual = TVB if j == 1 else EMISSORAS.get(norm(cab[j]), str(cab[j]).strip())
        if atual and norm(sub[j]) == "AUD":
            cols.setdefault(atual, {})["aud"] = j
        elif atual and norm(sub[j]).startswith("SHR"):
            cols.setdefault(atual, {})["shr"] = j
        if pd.isna(sub[j]):
            atual = None
    ult_num = max(c for d in cols.values() for c in d.values())
    # colunas de "o que estava no ar": texto na linha 0 depois dos números (a 1ª é do programa, as outras das concorrentes)
    col_txt = [j for j in range(ult_num + 1, len(cab)) if pd.notna(cab[j]) and len(str(cab[j]).strip()) > 1]
    dono_txt = {}
    for k, j in enumerate(col_txt):
        n = norm(cab[j])
        dono_txt[j] = TVB if k == 0 else next((v for kk, v in EMISSORAS.items() if n.startswith(kk) or kk in n), None) or \
            ("Record" if "RECORD" in n else "Aratu" if "ARATU" in n else "Band" if "BAND" in n else str(cab[j]).strip())
    linhas = [(i, _min(raw.iat[i, 0])) for i in range(2, len(raw))]
    linhas = [(i, m) for i, m in linhas if m]
    letra = next((re.search(r"\((\w)\)", str(raw.iat[i, 0]))[1] for i, _ in linhas if re.search(r"\((\w)\)", str(raw.iat[i, 0]))), None)
    data, aviso = data_do_arquivo(nome, letra)
    avisos = [aviso] if aviso else []
    if data is None:
        return pd.DataFrame(columns=COLS_MIN), pd.DataFrame(columns=COLS_NOAR), avisos
    recs = []
    for i, m in linhas:
        for e, c in cols.items():
            recs.append((data, programa, "consolidado", m, e, _num(raw.iat[i, c["aud"]]) if "aud" in c else np.nan,
                         _num(raw.iat[i, c["shr"]]) if "shr" in c else (100.0 if e == TLE else np.nan)))
    MIN = pd.DataFrame(recs, columns=COLS_MIN)
    # o que estava no ar: cada anotação começa no minuto da linha (ou no horário escrito) e vai até a próxima anotação
    noar = []
    fim_prog = linhas[-1][1] if linhas else None
    for j, e in dono_txt.items():
        notas = [(m, str(raw.iat[i, j]).strip()) for i, m in linhas if pd.notna(raw.iat[i, j]) and str(raw.iat[i, j]).strip()]
        for k, (m, txt) in enumerate(notas):
            titulo, ini, fim = separa_titulo(txt)
            ini = ini or m
            prox = notas[k + 1][0] if k + 1 < len(notas) else _mais(fim_prog)
            fim = fim or _mais(prox, -1)
            if fim < ini:
                fim = ini
            noar.append((data, programa, e, titulo, ini, fim, _item(titulo)))
    return MIN, pd.DataFrame(noar, columns=COLS_NOAR), avisos


def ler_previa(arq, nome=None):
    """Prévia do dia: duas linhas por minuto (audiência; share em fração). Devolve (MIN, avisos)."""
    nome = nome or getattr(arq, "name", "")
    raw = next(iter(_planilha(arq).values()))
    i_cab = next(i for i in range(min(10, len(raw))) if norm(raw.iat[i, 0]) in ("MIN", "MINUTO"))
    ems = {j: EMISSORAS.get(norm(raw.iat[i_cab, j]), str(raw.iat[i_cab, j]).strip()) for j in range(1, raw.shape[1])
           if pd.notna(raw.iat[i_cab, j])}
    programa = _programa("", nome) or "Jornal da Manhã"
    letra = None
    recs = []
    i = i_cab + 1
    while i < len(raw):
        m = _min(raw.iat[i, 0])
        if m and not re.search(r"\d\s*-\s*\d", str(raw.iat[i, 0])):          # "06:00 - 08:28" é a linha de média
            lt = re.search(r"\((\w)\)", str(raw.iat[i, 0]))
            letra = letra or (lt[1] if lt else None)
            prox = raw.iloc[i + 1] if i + 1 < len(raw) and _min(raw.iat[i + 1, 0]) is None else None
            for j, e in ems.items():
                a = _num(raw.iat[i, j])
                s = _num(prox.iloc[j]) * 100 if prox is not None else np.nan
                recs.append([None, programa, "prévia", m, e, a, s])
            i += 2 if prox is not None else 1
        else:
            i += 1
    data, aviso = data_do_arquivo(nome, letra)
    if data is None:
        return pd.DataFrame(columns=COLS_MIN), [aviso]
    for r in recs:
        r[0] = data
    return pd.DataFrame(recs, columns=COLS_MIN), [aviso] if aviso else []


def ler_qualificacao(arq):
    """Planilha de qualificação: uma aba por mês (PROGRAMA, DATA, HORA INÍCIO, HORA FIM, MATÉRIA, CATEGORIA…)."""
    out = []
    for aba, raw in _planilha(arq).items():
        i_cab = next((i for i in range(min(6, len(raw))) if "MATERIA" in " ".join(norm(c) for c in raw.iloc[i])), None)
        if i_cab is None:
            continue
        cab = [norm(c) for c in raw.iloc[i_cab]]
        col = lambda *nomes: next((cab.index(n) for n in nomes if n in cab), None)       # noqa: E731
        cp, cd, ci, cf, cm = col("PROGRAMA"), col("DATA"), col("HORA INICIO"), col("HORA FIM"), col("MATERIA")
        cc, cs, cr = col("CATEGORIA"), col("SUBCATEGORIA"), col("REGIAO")
        for i in range(i_cab + 1, len(raw)):
            r = raw.iloc[i]
            if pd.isna(r.iloc[cm]) or pd.isna(r.iloc[cd]):
                continue
            d = pd.to_datetime(r.iloc[cd], errors="coerce", dayfirst=True)
            if pd.isna(d):
                continue
            g = lambda c: (str(r.iloc[c]).strip() if c is not None and pd.notna(r.iloc[c]) else None)   # noqa: E731
            out.append((d.normalize(), _programa(g(cp) or "") or g(cp), _min(r.iloc[ci]), _min(r.iloc[cf]),
                        re.sub(r"\s+", " ", str(r.iloc[cm])).strip(), g(cc), g(cs), g(cr)))
    return pd.DataFrame(out, columns=COLS_QUAL)


def ler_arquivos(arquivos):
    """Lê vários arquivos (xlsx soltos ou .zip). Devolve dict(MIN, NOAR, QUAL, avisos, lidos, ignorados)."""
    itens = []
    for a in arquivos:
        nome = getattr(a, "name", str(a))
        bruto = a.read() if hasattr(a, "read") else open(a, "rb").read()
        if hasattr(a, "seek"):
            a.seek(0)
        if nome.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(bruto)) as z:
                for n in z.namelist():
                    if n.lower().endswith(".xlsx") and not os.path.basename(n).startswith(("~$", ".")):
                        itens.append((n, z.read(n)))
        else:
            itens.append((nome, bruto))
    mins, noars, quals, avisos, lidos, ign = [], [], [], [], [], []
    for nome, bruto in itens:
        b = io.BytesIO(bruto)
        b.name = nome
        try:
            t = tipo_arquivo(b, nome)
            if t == "consolidado":
                m, n, av = ler_consolidado(b, nome)
                mins.append(m), noars.append(n), avisos.extend(av)
            elif t == "prévia":
                m, av = ler_previa(b, nome)
                mins.append(m), avisos.extend(av)
            elif t == "qualificação":
                quals.append(ler_qualificacao(b))
            else:
                ign.append(os.path.basename(nome))
                continue
            lidos.append((os.path.basename(nome), t))
        except Exception as ex:
            ign.append(f"{os.path.basename(nome)} ({ex.__class__.__name__})")
    mins, noars = [m for m in mins if len(m)], [n for n in noars if len(n)]     # arquivos que ficaram de fora não entram
    MIN = pd.concat(mins, ignore_index=True) if mins else pd.DataFrame(columns=COLS_MIN)
    NOAR = pd.concat(noars, ignore_index=True) if noars else pd.DataFrame(columns=COLS_NOAR)
    for d_ in (MIN, NOAR):
        d_["data"] = pd.to_datetime(d_["data"])
    QUAL = pd.concat(quals, ignore_index=True) if quals else pd.DataFrame(columns=COLS_QUAL)
    # o mesmo dia e programa enviado duas vezes (ex.: dois arquivos com a mesma data no nome)
    if len(MIN):
        k = MIN.groupby(["data", "programa", "tipo", "minuto", "emissora"], observed=True).size()
        rep = sorted({(d, p) for (d, p, *_), n in k.items() if n > 1})
        for d, p in rep:
            avisos.append(f"{p} de {d:%d/%m/%Y} veio em mais de um arquivo: ficou o último. Confira as datas dos nomes.")
        MIN = MIN.drop_duplicates(["data", "programa", "tipo", "minuto", "emissora"], keep="last")
    return dict(MIN=MIN, NOAR=NOAR, QUAL=QUAL, avisos=avisos, lidos=lidos, ignorados=ign)


def mesclar(atual, novo):
    """Junta envios: o consolidado de um dia substitui a prévia do mesmo dia e programa; o mesmo dia enviado de novo
    substitui o anterior. Devolve dict com MIN, NOAR, QUAL."""
    out = {}
    MIN_a, MIN_n = atual.get("MIN"), novo.get("MIN")
    if MIN_a is None or not len(MIN_a):
        MIN = MIN_n.copy()
    else:
        chave_n = set(zip(MIN_n["data"], MIN_n["programa"], MIN_n["tipo"]))
        cons_n = {(d, p) for d, p, t in chave_n if t == "consolidado"}
        fica = ~pd.Series([(d, p, t) in chave_n or (t == "prévia" and (d, p) in cons_n)
                           for d, p, t in zip(MIN_a["data"], MIN_a["programa"], MIN_a["tipo"])], index=MIN_a.index)
        MIN = pd.concat([MIN_a[fica], MIN_n], ignore_index=True)
    # se já existe o consolidado do dia, a prévia que chegar depois não entra
    cons = set(zip(*[MIN.loc[MIN["tipo"] == "consolidado", c] for c in ("data", "programa")]))
    MIN = MIN[~((MIN["tipo"] == "prévia") & pd.Series([(d, p) in cons for d, p in zip(MIN["data"], MIN["programa"])], index=MIN.index))]
    out["MIN"] = MIN.reset_index(drop=True)
    for k, chave in (("NOAR", ["data", "programa"]), ("QUAL", ["data", "programa"])):
        a, n = atual.get(k), novo.get(k)
        if a is None or not len(a):
            out[k] = n.copy() if n is not None else None
            continue
        if n is None or not len(n):
            out[k] = a
            continue
        dias = set(map(tuple, n[chave].drop_duplicates().values))
        out[k] = pd.concat([a[[tuple(x) not in dias for x in a[chave].values]], n], ignore_index=True)
    return out


# ============================================================================================ cálculos
def minutos(MIN, data, programa):
    d = MIN[(MIN["data"] == data) & (MIN["programa"] == programa)]
    if d.empty:
        return d, None
    tipo = "consolidado" if (d["tipo"] == "consolidado").any() else "prévia"
    return d[d["tipo"] == tipo], tipo


def referencia(MIN, data, programa, n=4):
    """Média, minuto a minuto, dos n mesmos dias da semana anteriores (só consolidado). Devolve (DataFrame, datas)."""
    d = MIN[(MIN["programa"] == programa) & (MIN["tipo"] == "consolidado") & (MIN["data"] < data)]
    datas = sorted({x for x in d["data"].unique() if pd.Timestamp(x).dayofweek == pd.Timestamp(data).dayofweek})[-n:]
    r = d[d["data"].isin(datas)].groupby(["minuto", "emissora"], as_index=False)[["aud", "shr"]].mean()
    return r, datas


def media_dia(MIN, programa=None, tipo_pref="consolidado"):
    """Média de cada dia (programa × emissora): a média dos minutos do programa."""
    d = MIN if programa is None else MIN[MIN["programa"] == programa]
    if d.empty:
        return pd.DataFrame(columns=["data", "programa", "tipo", "emissora", "aud", "shr"])
    # um tipo por dia: o consolidado, se houver
    cons = set(zip(d.loc[d["tipo"] == "consolidado", "data"], d.loc[d["tipo"] == "consolidado", "programa"]))
    d = d[(d["tipo"] == "consolidado") | ~pd.Series([(a, b) in cons for a, b in zip(d["data"], d["programa"])], index=d.index)]
    return d.groupby(["data", "programa", "tipo", "emissora"], as_index=False)[["aud", "shr"]].mean()


def principal_concorrente(MD, programa):
    x = MD[(MD["programa"] == programa) & ~MD["emissora"].isin([TVB] + AGREGADOS)]
    return x.groupby("emissora")["aud"].mean().idxmax() if len(x) else None


def materias(MIN, NOAR, QUAL, data, programa, rival=None):
    """Uma linha por item do programa no dia: audiência e share médios, ganho ou perda do começo ao fim, vantagem sobre a
    principal concorrente e o que ela exibia; categoria quando a qualificação cobre o dia."""
    m, tipo = minutos(MIN, data, programa)
    if m is None or m.empty or NOAR is None or NOAR.empty:
        return pd.DataFrame()
    m = m.assign(emissora=m["emissora"].astype(str))
    piv_a = m.set_index(["minuto", "emissora"])["aud"].unstack().sort_index()
    piv_s = m.set_index(["minuto", "emissora"])["shr"].unstack().sort_index()
    nd = NOAR[(NOAR["data"] == data) & (NOAR["programa"] == programa)]
    meus = nd[nd["emissora"] == TVB].sort_values("ini")
    q = QUAL[(QUAL["data"] == data) & (QUAL["programa"] == programa)] if QUAL is not None and len(QUAL) else pd.DataFrame()
    q_tit = {norm(t): r for t, r in zip(q["titulo"], q.to_dict("records"))} if len(q) else {}
    if rival is None:
        cand = [e for e in piv_a.columns if e not in [TVB] + AGREGADOS]
        rival = max(cand, key=lambda e: piv_a[e].mean()) if cand else None
    deles = nd[nd["emissora"] == rival] if rival else nd.iloc[0:0]
    idx = np.array(piv_a.index, dtype=object)                     # minutos em ordem ("HH:MM" ordena como texto)
    a_tv, s_tv = piv_a[TVB].to_numpy(float), piv_s[TVB].to_numpy(float)
    a_rv = piv_a[rival].to_numpy(float) if rival in piv_a.columns else None
    d_ini, d_fim, d_tit = deles["ini"].to_numpy(object), deles["fim"].to_numpy(object), deles["titulo"].to_numpy(object)
    d_ini_m = np.array([_minutos(x) for x in d_ini]) if len(d_ini) else np.array([])
    d_fim_m = np.array([_minutos(x) for x in d_fim]) if len(d_fim) else np.array([])
    out = []
    for ini, fim, item, titulo in zip(meus["ini"], meus["fim"], meus["item"], meus["titulo"]):
        a0_, b0_ = np.searchsorted(idx, ini, "left"), np.searchsorted(idx, fim, "right")
        if b0_ <= a0_:
            continue
        a, s_ = a_tv[a0_:b0_], s_tv[a0_:b0_]
        antes = a_tv[a0_ - 1] if a0_ > 0 else a[0]
        ra = a_rv[a0_:b0_] if a_rv is not None else None
        exib = None
        if len(d_ini_m):                                          # o que a concorrente exibia por mais tempo no trecho
            sob = np.minimum(d_fim_m, _minutos(fim)) - np.maximum(d_ini_m, _minutos(ini))
            if (sob >= 0).any():
                exib = d_tit[int(np.argmax(sob))]
        qq = q_tit.get(norm(titulo), {})
        out.append(dict(ini=ini, fim=fim, minutos=int(b0_ - a0_), item=item, titulo=titulo, aud=np.nanmean(a), shr=np.nanmean(s_),
                        ganho=a[-1] - antes, rival_aud=np.nanmean(ra) if ra is not None else np.nan,
                        vantagem=np.nanmean(a) - np.nanmean(ra) if ra is not None else np.nan, rival_exibia=exib, rival=rival,
                        categoria=qq.get("categoria"), subcategoria=qq.get("subcategoria"), regiao=qq.get("regiao")))
    return pd.DataFrame(out)


def _minutos(hm):
    h, m = map(int, hm.split(":"))
    return h * 60 + m


def leitura_trilho(m, ref=None, rival=None):
    """Frases sobre o dia: pico e vale da TV Bahia, maior ganho e maior perda em 5 minutos, minuto mais apertado."""
    pa = m.pivot_table(index="minuto", columns="emissora", values="aud").sort_index()
    if TVB not in pa:
        return []
    s = pa[TVB].dropna()
    if len(s) < 6:
        return []
    fr = [f"Pico da TV Bahia: <b>{s.max():.1f}</b> às {s.idxmax()}; menor valor: <b>{s.min():.1f}</b> às {s.idxmin()}."]
    d5 = (s - s.shift(5)).dropna()
    if len(d5):
        fr.append(f"Maior ganho em 5 minutos: <b>+{d5.max():.1f}</b> até {d5.idxmax()}; maior perda: <b>{d5.min():.1f}</b> até {d5.idxmin()}.")
    if rival and rival in pa:
        dif = (pa[TVB] - pa[rival]).dropna()
        if len(dif):
            fr.append(f"Minuto mais apertado com a {rival}: <b>{dif.idxmin()}</b> (diferença de {dif.min():.1f} pt).")
    if ref is not None and len(ref):
        r = ref[ref["emissora"] == TVB].set_index("minuto")["aud"]
        comum = s.index.intersection(r.index)
        if len(comum):
            dd = (s[comum] - r[comum]).mean()
            fr.append(f"Na média do programa, {'acima' if dd >= 0 else 'abaixo'} dos 4 mesmos dias anteriores: <b>{dd:+.1f}</b> pt.")
    return fr


def por_categoria(MIN, NOAR, QUAL, programa, datas):
    """Matérias qualificadas no período: quantas, minutos, share médio e o quanto ficam acima/abaixo do share do
    programa no próprio dia (o efeito do dia sai da conta)."""
    linhas = []
    datas = list(datas)
    MIN = MIN[(MIN["programa"] == programa) & MIN["data"].isin(datas)]
    NOAR = NOAR[(NOAR["programa"] == programa) & NOAR["data"].isin(datas)] if NOAR is not None else NOAR
    QUAL = QUAL[(QUAL["programa"] == programa) & QUAL["data"].isin(datas)] if QUAL is not None and len(QUAL) else QUAL
    por_dia = {d: g for d, g in MIN.groupby("data", observed=True)}
    for d in datas:
        if d not in por_dia:
            continue
        mt = materias(por_dia[d], NOAR, QUAL, d, programa)
        if mt.empty:
            continue
        m, _ = minutos(por_dia[d], d, programa)
        base = m[m["emissora"] == TVB]["shr"].mean()
        mt = mt[mt["item"] == "matéria"].copy()
        mt["dif_shr"] = mt["shr"] - base
        mt["data"] = d
        linhas.append(mt)
    if not linhas:
        return pd.DataFrame(), pd.DataFrame()
    t = pd.concat(linhas, ignore_index=True)
    q = t.dropna(subset=["categoria"])
    if q.empty:
        return t, pd.DataFrame()
    g = q.groupby("categoria").agg(materias=("titulo", "size"), minutos=("minutos", "sum"), shr=("shr", "mean"),
                                   dif_shr=("dif_shr", "mean"), ganho=("ganho", "mean")).sort_values("dif_shr", ascending=False)
    return t, g


def recordes(MD, programa, met="aud", n=5):
    x = MD[(MD["programa"] == programa) & (MD["emissora"] == TVB) & (MD["tipo"] == "consolidado")]
    return x.nlargest(n, met)[["data", met]]


# ============================================================================================ demonstração
_TEMAS = {   # títulos e categorias INVENTADOS para a demonstração
    "Cidade&Serviço": ["Obras mudam o trânsito na avenida principal", "Fila para vacina movimenta posto do bairro",
                       "Feira de empregos oferece 500 vagas", "Chuva alaga ruas na região central", "Ônibus terão novos horários",
                       "Mutirão de documentos no fim de semana", "Preço da cesta básica sobe no mês"],
    "Violência": ["Polícia prende suspeito de assalto a ônibus", "Operação apreende armas no subúrbio",
                  "Moradores pedem mais policiamento"],
    "Acidente": ["Acidente deixa feridos na rodovia", "Carro bate em poste e interdita via"],
    "Cultura&Turismo&Lazer": ["Festa de largo reúne milhares de pessoas", "Exposição gratuita abre no centro histórico",
                              "Praias lotadas no feriado", "Grupo de samba ensaia para o verão"],
    "Saúde": ["Casos de dengue crescem no interior", "Hospital amplia atendimento infantil"],
    "Política": ["Câmara vota orçamento do município", "Assembleia aprova novo projeto"],
    "Economia": ["Comércio espera vendas maiores no fim do ano", "Gasolina fica mais cara nos postos"],
}
_PESO_CAT = {"Cidade&Serviço": .4, "Violência": .14, "Acidente": .1, "Cultura&Turismo&Lazer": .16, "Saúde": .08, "Política": .05,
             "Economia": .07}
_EFEITO_CAT = {"Cidade&Serviço": .4, "Violência": 1.1, "Acidente": .8, "Cultura&Turismo&Lazer": -.6, "Saúde": .1,
               "Política": -1.2, "Economia": -.2}
# programas da demonstração: (início, fim, nível de audiência da TV Bahia, TLE médio)
GRADE_DEMO = {"Jornal da Manhã": ("06:00", "08:29", 11.5, 22.0), "Bahia Meio Dia": ("11:45", "12:59", 16.0, 36.0),
              "BATV": ("19:10", "19:44", 25.0, 50.0)}
EMIS_DEMO = {"Record": "TV Mar Azul", "Aratu": "TV Cidade Alta", "Band": "Rede Horizonte"}     # concorrentes inventadas
PROG_RIVAL_DEMO = {"TV Mar Azul": "Acorda Mar Azul", "TV Cidade Alta": "Cidade Alerta Alta", "Rede Horizonte": "Horizonte Agora"}


def _faixa_min(ini, fim):
    a, b = _minutos(ini), _minutos(fim)
    return [f"{t // 60:02d}:{t % 60:02d}" for t in range(a, b + 1)]


def ficticio(fim=None, inicio="2025-01-02", semente=21):
    """Tudo FICTÍCIO: minuto a minuto (consolidado; o último dia só em prévia), o que estava no ar, qualificação das
    matérias e perfil do público. Concorrentes com nomes inventados."""
    rng = np.random.default_rng(semente)
    fim = pd.Timestamp(fim or pd.Timestamp.today().normalize() - pd.offsets.BDay(1)).normalize()
    dias = pd.bdate_range(inicio, fim)
    ems = [TVB, EMIS_DEMO["Record"], EMIS_DEMO["Aratu"], EMIS_DEMO["Band"], "OCA", "Canais Pagos", "NI Conteúdo", "NI Falha"]
    prop = np.array([.0, .17, .08, .02, .015, .02, .16, .04])          # fração do TLE (a TV Bahia fica com o resto)
    recs, noar, qual, perf = [], [], [], []
    for programa, (ini, f_, nivel, tle0) in GRADE_DEMO.items():
        mins_ = _faixa_min(ini, f_)
        n = len(mins_)
        curva = np.linspace(0, 1, n)
        for d in dias:
            sazon = 1 + .06 * np.sin((d.dayofyear / 365) * 2 * np.pi + .8) + (.03 if d.dayofweek == 4 else 0)
            tend = 1 + .03 * (d.year - 2025)
            tle = tle0 * sazon * (0.75 + .4 * curva if programa == "Jornal da Manhã" else 0.92 + .12 * curva) \
                * (1 + rng.normal(0, .03))
            tle = tle * (1 + np.cumsum(rng.normal(0, .004, n)))
            # grade do dia: escalada, blocos de matérias e intervalos
            itens, t = [], 0
            itens.append(("ESCALADA", 0, min(6, n - 1), "escalada"))
            t = 7
            bloco = 0
            while t < n - 3:
                dur_bloco = int(rng.integers(14, 26))
                fim_b = min(t + dur_bloco, n - 1)
                while t < fim_b:
                    cat = rng.choice(list(_PESO_CAT), p=np.array(list(_PESO_CAT.values())) / sum(_PESO_CAT.values()))
                    dur = int(rng.integers(2, 8))
                    tit = rng.choice(_TEMAS[cat])
                    itens.append((str(tit).upper(), t, min(t + dur - 1, fim_b), "matéria", cat))
                    t += dur
                if t < n - 3:
                    itens.append(("INTERVALO", t, min(t + 3, n - 1), "intervalo"))
                    t += 4
                bloco += 1
            efeito = np.zeros(n)
            for it in itens:
                a_, b_ = it[1], it[2]
                if it[3] == "intervalo":
                    efeito[a_:b_ + 1] -= .09
                elif it[3] == "matéria":
                    efeito[a_:b_ + 1] += _EFEITO_CAT[it[4]] / 30 + rng.normal(0, .015)
            share_tvb = np.clip((nivel / tle0) * tend * (1 + efeito) * (1 + rng.normal(0, .02)) + rng.normal(0, .015, n), .2, .8)
            fr = np.outer(np.ones(n), prop) * (1 + rng.normal(0, .12, (n, len(ems))))
            fr[:, 0] = 0
            fr = fr / fr.sum(1, keepdims=True) * (1 - share_tvb)[:, None]
            fr[:, 0] = share_tvb
            aud = fr * tle[:, None]
            tipo = "prévia" if d == dias[-1] else "consolidado"
            if tipo == "prévia":
                aud = aud * (1 + rng.normal(0, .03, aud.shape))
            tot = aud.sum(1)
            todos = np.column_stack([aud, tot])                    # n minutos × (emissoras + TLE)
            shr = np.column_stack([aud / tot[:, None] * 100, np.full(n, 100.0)])
            recs.append((d, programa, tipo, mins_, todos, shr))
            if tipo == "consolidado":
                for it in itens:
                    noar.append((d, programa, TVB, it[0], mins_[it[1]], mins_[it[2]], it[3]))
                    if it[3] == "matéria" and d >= pd.Timestamp("2026-01-01") and rng.random() < .92:
                        qual.append((d, programa, mins_[it[1]], mins_[it[2]], it[0], it[4],
                                     rng.choice(["Factual", "Não factual"], p=[.4, .6]),
                                     rng.choice(["Capital", "Interior", "Nacional"], p=[.6, .3, .1])))
                # a principal concorrente: o programa dela em blocos
                rival = EMIS_DEMO["Record"]
                t = 0
                while t < n:
                    dur = int(rng.integers(3, 12))
                    cat = rng.choice(list(_TEMAS))
                    tit = "INTERVALO" if rng.random() < .18 else "VIVO: " + str(rng.choice(_TEMAS[cat])).upper()
                    noar.append((d, programa, rival, tit, mins_[t], mins_[min(t + dur - 1, n - 1)], _item(tit)))
                    t += dur
            # perfil do público (fictício), um por dia
            base_idade = {"Jornal da Manhã": [4, 2.5, 3, 6, 25, 20, 39.5], "Bahia Meio Dia": [6, 4, 5, 9, 24, 19, 33],
                          "BATV": [7, 5, 6, 11, 26, 18, 27]}[programa]
            idade = np.clip(np.array(base_idade) * (1 + rng.normal(0, .12, 7)), .5, None)
            idade = idade / idade.sum() * 100
            mulheres = np.clip({"Jornal da Manhã": 56, "Bahia Meio Dia": 58, "BATV": 55}[programa] + rng.normal(0, 3), 40, 70)
            classe = np.clip(np.array({"Jornal da Manhã": [30, 17, 23, 30], "Bahia Meio Dia": [26, 18, 25, 31],
                                       "BATV": [28, 19, 24, 29]}[programa]) * (1 + rng.normal(0, .1, 4)), 2, None)
            classe = classe / classe.sum() * 100
            for s_, v in zip(FAIXAS_IDADE, idade):
                perf.append((d, programa, "Idade", s_, v))
            perf.append((d, programa, "Gênero", "Mulheres", mulheres))
            perf.append((d, programa, "Gênero", "Homens", 100 - mulheres))
            for s_, v in zip(CLASSES, classe):
                perf.append((d, programa, "Classe", s_, v))
            perf.append((d, programa, "Indivíduos", "Audiência (total indivíduos)",
                         float(aud[:, 0].mean() * .42 * (1 + rng.normal(0, .05)))))
    nomes = ems + [TLE]
    k = len(nomes)
    tam = [len(r[3]) * k for r in recs]
    MIN = pd.DataFrame({
        "data": np.repeat([r[0] for r in recs], tam),
        "programa": pd.Categorical(np.repeat([r[1] for r in recs], tam)),
        "tipo": pd.Categorical(np.repeat([r[2] for r in recs], tam)),
        "minuto": np.concatenate([np.repeat(r[3], k) for r in recs]),
        "emissora": pd.Categorical(np.tile(nomes, sum(len(r[3]) for r in recs))),
        "aud": np.round(np.concatenate([r[4].ravel() for r in recs]), 3),
        "shr": np.round(np.concatenate([r[5].ravel() for r in recs]), 3)})
    return dict(MIN=MIN, NOAR=pd.DataFrame(noar, columns=COLS_NOAR), QUAL=pd.DataFrame(qual, columns=COLS_QUAL),
                PERF=pd.DataFrame(perf, columns=["data", "programa", "grupo", "segmento", "pct"]))


FAIXAS_IDADE = ["04-11", "12-17", "18-24", "25-34", "35-49", "50-59", "60+"]
CLASSES = ["AB", "C1", "C2", "DE"]


def afinidade(PERF, programa, datas):
    """Perfil do programa no período ÷ perfil médio dos três telejornais no mesmo período × 100 (100 = igual à média)."""
    p = PERF[PERF["data"].isin(datas) & PERF["grupo"].isin(["Idade", "Gênero", "Classe"])]
    if p.empty:
        return pd.DataFrame()
    prog = p[p["programa"] == programa].groupby(["grupo", "segmento"])["pct"].mean()
    todos = p.groupby(["grupo", "segmento"])["pct"].mean()
    return pd.DataFrame({"pct": prog, "media": todos, "indice": prog / todos * 100}).reset_index()


def intervalos(MIN, NOAR, data, programa):
    """Cada intervalo do programa no dia: quanto a TV Bahia perdeu (do minuto anterior ao último minuto do intervalo),
    quanto as TVs ligadas variaram e qual emissora (ou agregado) mais ganhou no mesmo trecho."""
    m, _ = minutos(MIN, data, programa)
    if m is None or m.empty or NOAR is None or NOAR.empty:
        return pd.DataFrame()
    m = m.assign(emissora=m["emissora"].astype(str))
    pa = m.set_index(["minuto", "emissora"])["aud"].unstack().sort_index()
    idx = np.array(pa.index, dtype=object)
    it = NOAR[(NOAR["data"] == data) & (NOAR["programa"] == programa) & (NOAR["emissora"] == TVB) & (NOAR["item"] == "intervalo")]
    out = []
    for ini, fim in zip(it["ini"], it["fim"]):
        a, b = np.searchsorted(idx, ini, "left"), np.searchsorted(idx, fim, "right") - 1
        if b < a:
            continue
        a0 = max(a - 1, 0)
        dif = pa.iloc[b] - pa.iloc[a0]
        outras = dif.drop([TVB, TLE], errors="ignore").dropna()
        dest = outras.idxmax() if len(outras) and outras.max() > 0 else None
        out.append(dict(ini=ini, fim=fim, tvb=dif.get(TVB, np.nan), tle=dif.get(TLE, np.nan), destino=dest,
                        destino_ganho=outras.max() if dest else np.nan))
    return pd.DataFrame(out)
