import os
import time
import json
import re
import sys
import html
from typing import List, Dict, Any, Tuple, Optional
import requests
from bs4 import BeautifulSoup
import psycopg2
import psycopg2.extras
from tenacity import retry, wait_exponential, stop_after_attempt
from dotenv import load_dotenv

# -------------------------
# Config
# -------------------------

ARQRIO_BASE_URL = "https://www.arqrio.com.br/curia/ajaxParoquiasRecuperarDetalhes.php?id="
REQ_DELAY_SECONDS = 1.0           # 1 req/s para o ARQRio
GEOCODE_DELAY_SECONDS = 1.2       # respeitar rate limit do Nominatim
GEOCODE_CACHE_FILE = "geocode_cache.json"

# Carrega .env
load_dotenv()

PGHOST = os.getenv("PGHOST", "localhost")
PGPORT = int(os.getenv("PGPORT", "5432"))
PGUSER = os.getenv("PGUSER", "appuser")
PGPASSWORD = os.getenv("PGPASSWORD", "senha123")
PGDATABASE = os.getenv("PGDATABASE", "paroquiasdb")
GEOCODER_USER_AGENT = os.getenv("GEOCODER_USER_AGENT", "arqrio-paroquias-etl/1.0")

# -------------------------
# Geocoding (Nominatim) c/ cache
# -------------------------

def load_geocode_cache() -> Dict[str, Tuple[float, float]]:
    if os.path.exists(GEOCODE_CACHE_FILE):
        with open(GEOCODE_CACHE_FILE, "r", encoding="utf-8") as f:
            try:
                data = json.load(f)
                return {k: tuple(v) for k, v in data.items()}
            except:
                return {}
    return {}

def save_geocode_cache(cache: Dict[str, Tuple[float, float]]) -> None:
    with open(GEOCODE_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({k: [v[0], v[1]] for k, v in cache.items()}, f, ensure_ascii=False, indent=2)

GEOCODE_CACHE = load_geocode_cache()

@retry(wait=wait_exponential(min=2, max=30), stop=stop_after_attempt(5))
def geocode_address(addr: str) -> Optional[Tuple[float, float]]:
    """
    Usa Nominatim para geocodificar. Retorna (lat, lon) ou None.
    Cacheia resultados para evitar repetição.
    """
    a = addr.strip()
    if not a:
        return None
    if a in GEOCODE_CACHE:
        return GEOCODE_CACHE[a]

    # Nominatim exige User-Agent identificável
    headers = {"User-Agent": GEOCODER_USER_AGENT}
    params = {"q": a, "format": "json", "addressdetails": 0, "limit": 1}
    time.sleep(GEOCODE_DELAY_SECONDS)
    r = requests.get("https://nominatim.openstreetmap.org/search", headers=headers, params=params, timeout=30)
    if r.status_code == 200:
        data = r.json()
        if isinstance(data, list) and data:
            lat = float(data[0]["lat"])
            lon = float(data[0]["lon"])
            GEOCODE_CACHE[a] = (lat, lon)
            save_geocode_cache(GEOCODE_CACHE)
            return lat, lon
    return None

# -------------------------
# Parsing helpers
# -------------------------

def limpa(s: str) -> str:
    return re.sub(r'\s+', ' ', s or '').strip()

def extrai_cep_cidade_uf(linha: str) -> Tuple[str, str, str]:
    s = limpa(linha)
    m = re.match(r'(?i)\b(\d{5}-?\d{3})\b\s*-\s*([^,-]+)[,-]\s*([A-Z]{2})', s)
    if m:
        cep = m.group(1)
        cidade = limpa(m.group(2))
        uf = m.group(3).upper()
        return cep, cidade, uf
    return '', '', ''

def extrai_telefones(linha: str) -> List[str]:
    s = limpa(linha)
    s = re.sub(r'(?i)^\s*(Telefones?|Tel\.?):\s*', '', s)
    tels = re.findall(r'\(\d{2}\)\d{4,5}-\d{4}', s)
    movs = re.findall(r'\b\d{5}-\d{4}\b', s)
    # adiciona móveis sem DDD se não duplicar
    for m in movs:
        if not any(m in t for t in tels):
            tels.append(m)
    # dedup
    return list(dict.fromkeys(tels))

def extrai_email(linha: str) -> str:
    s = limpa(linha)
    s = re.sub(r'(?i)^\s*E-mail:\s*', '', s)
    m = re.search(r'[\w\.-]+@[\w\.-]+\.\w+', s)
    return m.group(0) if m else ''

def eh_linha_telefone(l: str) -> bool:
    return bool(re.search(r'(?i)^\s*(Telefones?|Tel\.?):', l))

def eh_linha_email(l: str) -> bool:
    return bool(re.search(r'(?i)^\s*E-mail:', l))

def eh_linha_endereco(l: str) -> bool:
    return bool(re.search(r'(?i)\b(Rua|Avenida|Av\.|Largo|Praça|Estrada|Rodovia|Travessa|Tv\.|Alameda|Al\.)\b', l))

def eh_linha_cep(l: str) -> bool:
    return bool(re.search(r'\b\d{5}-?\d{3}\b', l))

def normaliza_cargo(l: str) -> Tuple[str, str]:
    s = limpa(l)
    if ' - ' in s:
        cargo, nome = s.split(' - ', 1)
        return limpa(cargo), limpa(nome)
    m = re.match(r'(?i)^(Pároco|Vigário Paroquial|Reitor|Diácono|Padre|Monsenhor|Bispo)\b.*', s)
    if m:
        return m.group(1), s
    return 'Outro', s

# -------------------------
# Parse HTML de uma paróquia do ARQRio
# -------------------------

def parse_paroquia_html(raw_html: str) -> Dict[str, Any]:
    # As respostas vêm como HTML inline de um modal; convertemos para texto estruturado
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text("\n", strip=True)
    linhas = [limpa(x) for x in text.split("\n") if limpa(x)]
    # Ex.: primeira linha é nome; e existem marcadores "Clérigos", "Locais de culto"
    dados = {
        "paroquia": {
            "nome": "",
            "forania": "",
            "data_criacao": "",
            "codigo": "",
            "endereco": "",
            "cep": "",
            "cidade": "",
            "uf": "",
            "email": "",
            "telefones": []
        },
        "clero": [],
        "locais_culto": []
    }

    # Encontra "Locais de culto"
    idx_locais = None
    for i, s in enumerate(linhas):
        if re.search(r'(?i)^Locais de culto', s):
            idx_locais = i
            break

    bloco_paroquia = linhas if idx_locais is None else linhas[:idx_locais]
    if bloco_paroquia:
        dados["paroquia"]["nome"] = bloco_paroquia[0]

    for s in bloco_paroquia[1:]:
        if re.search(r'(?i)Forania', s):
            dados["paroquia"]["forania"] = s
        elif re.search(r'(?i)Data\s*de\s*cria', s):
            dados["paroquia"]["data_criacao"] = s.split(':', 1)[-1].strip()
        elif re.search(r'(?i)^Código', s):
            dados["paroquia"]["codigo"] = s.split(':', 1)[-1].strip()
        elif eh_linha_email(s) and not dados["paroquia"]["email"]:
            dados["paroquia"]["email"] = extrai_email(s)
        elif eh_linha_telefone(s):
            dados["paroquia"]["telefones"].extend(extrai_telefones(s))
        elif eh_linha_endereco(s) and not dados["paroquia"]["endereco"]:
            dados["paroquia"]["endereco"] = s
        elif eh_linha_cep(s) and not dados["paroquia"]["cep"]:
            cep, cidade, uf = extrai_cep_cidade_uf(s)
            dados["paroquia"]["cep"] = cep
            dados["paroquia"]["cidade"] = cidade
            dados["paroquia"]["uf"] = uf
        elif re.search(r'(?i)^(Pároco|Vigário|Reitor|Exercício do Ministério|Diácono|Padre|Monsenhor)', s):
            cargo, nome = normaliza_cargo(s)
            dados["clero"].append({"cargo": cargo, "nome": nome})

    dados["paroquia"]["telefones"] = list(dict.fromkeys(dados["paroquia"]["telefones"]))

    # Locais de culto
    if idx_locais is not None:
        bloco_locais = linhas[idx_locais + 1:]
        i = 0
        while i < len(bloco_locais):
            nome_local = bloco_locais[i]
            # pula se não parecer título
            if eh_linha_email(nome_local) or eh_linha_telefone(nome_local) or eh_linha_cep(nome_local) or eh_linha_endereco(nome_local):
                i += 1
                continue
            local = {
                "nome_local": nome_local,
                "endereco": "",
                "cep": "",
                "cidade": "",
                "uf": "",
                "email": "",
                "telefones": [],
                "reitor": ""
            }
            i += 1
            while i < len(bloco_locais):
                s = bloco_locais[i]
                proximo_titulo = (
                    not eh_linha_email(s)
                    and not eh_linha_telefone(s)
                    and not eh_linha_cep(s)
                    and not eh_linha_endereco(s)
                    and not re.search(r'(?i)^Reitor\s*-', s)
                )
                if proximo_titulo:
                    break

                if eh_linha_endereco(s) and not local["endereco"]:
                    local["endereco"] = s
                elif eh_linha_cep(s) and not local["cep"]:
                    cep, cidade, uf = extrai_cep_cidade_uf(s)
                    local["cep"], local["cidade"], local["uf"] = cep, cidade, uf
                elif eh_linha_email(s) and not local["email"]:
                    local["email"] = extrai_email(s)
                elif eh_linha_telefone(s):
                    local["telefones"].extend(extrai_telefones(s))
                elif re.search(r'(?i)^Reitor\s*-', s) and not local["reitor"]:
                    local["reitor"] = s.split('-', 1)[-1].strip()
                i += 1

            local["telefones"] = list(dict.fromkeys(local["telefones"]))
            dados["locais_culto"].append(local)

    return dados

# -------------------------
# DB (criação de schema e upserts)
# -------------------------

DDL_SQL = """
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS btree_gin;

CREATE TABLE IF NOT EXISTS paroquias (
  id SERIAL PRIMARY KEY,
  fonte_id INTEGER UNIQUE,
  codigo TEXT UNIQUE,
  nome TEXT NOT NULL,
  forania TEXT,
  data_criacao DATE,
  endereco TEXT,
  cep TEXT,
  cidade TEXT,
  uf CHAR(2),
  email TEXT,
  telefones TEXT[],
  geom GEOGRAPHY(Point, 4326),
  slug TEXT,
  created_at TIMESTAMP DEFAULT now(),
  updated_at TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS clero (
  id SERIAL PRIMARY KEY,
  paroquia_id INTEGER NOT NULL REFERENCES paroquias(id) ON DELETE CASCADE,
  cargo TEXT,
  nome TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS locais_culto (
  id SERIAL PRIMARY KEY,
  paroquia_id INTEGER NOT NULL REFERENCES paroquias(id) ON DELETE CASCADE,
  nome_local TEXT NOT NULL,
  endereco TEXT,
  cep TEXT,
  cidade TEXT,
  uf CHAR(2),
  email TEXT,
  telefones TEXT[],
  geom GEOGRAPHY(Point, 4326),
  reitor TEXT
);

CREATE INDEX IF NOT EXISTS idx_paroquias_geom ON paroquias USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_locais_geom ON locais_culto USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_paroquias_nome_trgm ON paroquias USING GIN (nome gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_paroquias_cidade_trgm ON paroquias USING GIN (cidade gin_trgm_ops);
"""

UPSERT_PAROQUIA_SQL = """
INSERT INTO paroquias (fonte_id, codigo, nome, forania, data_criacao, endereco, cep, cidade, uf, email, telefones, geom, slug, updated_at)
VALUES (
  %(fonte_id)s, %(codigo)s, %(nome)s, %(forania)s, %(data_criacao)s, %(endereco)s, %(cep)s, %(cidade)s, %(uf)s, %(email)s, %(telefones)s,
  CASE
    WHEN %(lat)s IS NULL OR %(lon)s IS NULL THEN NULL
    ELSE ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
  END,
  %(slug)s, now()
)
ON CONFLICT (fonte_id) DO UPDATE SET
  codigo = EXCLUDED.codigo,
  nome = EXCLUDED.nome,
  forania = EXCLUDED.forania,
  data_criacao = EXCLUDED.data_criacao,
  endereco = EXCLUDED.endereco,
  cep = EXCLUDED.cep,
  cidade = EXCLUDED.cidade,
  uf = EXCLUDED.uf,
  email = EXCLUDED.email,
  telefones = EXCLUDED.telefones,
  geom = EXCLUDED.geom,
  slug = EXCLUDED.slug,
  updated_at = now()
RETURNING id;
"""

DELETE_CLERO_SQL = "DELETE FROM clero WHERE paroquia_id = %s;"
INSERT_CLERO_SQL = "INSERT INTO clero (paroquia_id, cargo, nome) VALUES (%s, %s, %s);"

DELETE_LOCAIS_SQL = "DELETE FROM locais_culto WHERE paroquia_id = %s;"
INSERT_LOCAIS_SQL = """
INSERT INTO locais_culto (paroquia_id, nome_local, endereco, cep, cidade, uf, email, telefones, geom, reitor)
VALUES (
  %(paroquia_id)s, %(nome_local)s, %(endereco)s, %(cep)s, %(cidade)s, %(uf)s, %(email)s, %(telefones)s,
  CASE
    WHEN %(lat)s IS NULL OR %(lon)s IS NULL THEN NULL
    ELSE ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
  END,
  %(reitor)s
);
"""

def slugify(s: str) -> str:
    s = limpa(s).lower()
    s = re.sub(r'[^a-z0-9\s-]', '', s)
    s = re.sub(r'\s+', '-', s)
    return s[:100]

def parse_data_criacao(raw: str) -> Optional[str]:
    # espera "20/11/1976" etc
    raw = limpa(raw)
    m = re.match(r'(\d{2})/(\d{2})/(\d{4})', raw)
    if m:
        d, mth, y = m.group(1), m.group(2), m.group(3)
        return f"{y}-{mth}-{d}"
    return None

def geocode_paroquia_record(p: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    endereco = p.get("endereco") or ""
    cep = p.get("cep") or ""
    cidade = p.get("cidade") or ""
    uf = p.get("uf") or ""
    addr_full = ", ".join([x for x in [endereco, cep, cidade, uf, "Brasil"] if x])
    if not endereco and not cep:
        return None, None
    coords = geocode_address(addr_full)
    if coords:
        return coords[0], coords[1]
    return None, None

def geocode_local_record(l: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    endereco = l.get("endereco") or ""
    cep = l.get("cep") or ""
    cidade = l.get("cidade") or ""
    uf = l.get("uf") or ""
    addr_full = ", ".join([x for x in [endereco, cep, cidade, uf, "Brasil"] if x])
    if not endereco and not cep:
        return None, None
    coords = geocode_address(addr_full)
    if coords:
        return coords[0], coords[1]
    return None, None

def ensure_schema(conn):
    with conn.cursor() as cur:
        cur.execute(DDL_SQL)
    conn.commit()

# -------------------------
# Coleta + ingestão
# -------------------------

def fetch_paroquia_html(paroquia_id: int) -> Optional[str]:
    url = f"{ARQRIO_BASE_URL}{paroquia_id}"
    r = requests.get(url, timeout=30)
    if r.status_code == 200:
        txt = r.text.strip()
        if txt and len(txt) > 10:
            return txt
    return None

def ingest_one(conn, fonte_id: int, raw_html: str) -> Optional[int]:
    parsed = parse_paroquia_html(raw_html)

    p = parsed["paroquia"]
    p_nome = p.get("nome") or ""
    if not p_nome:
        return None

    # monta registro da paróquia
    data_cri = parse_data_criacao(p.get("data_criacao") or "")
    slug = slugify(p_nome)
    lat, lon = geocode_paroquia_record(p)

    paroquia_row = {
        "fonte_id": fonte_id,
        "codigo": (p.get("codigo") or None),
        "nome": p_nome,
        "forania": (p.get("forania") or None),
        "data_criacao": data_cri,
        "endereco": (p.get("endereco") or None),
        "cep": (p.get("cep") or None),
        "cidade": (p.get("cidade") or None),
        "uf": (p.get("uf") or None),
        "email": (p.get("email") or None),
        "telefones": p.get("telefones") or None,
        "lat": lat,
        "lon": lon,
        "slug": slug
    }

    with conn.cursor(cursor_factory=psycopg2.extras.DictCursor) as cur:
        cur.execute(UPSERT_PAROQUIA_SQL, paroquia_row)
        new_id = cur.fetchone()[0]

        # CLERO
        cur.execute(DELETE_CLERO_SQL, (new_id,))
        for c in parsed["clero"]:
            cargo = c.get("cargo") or None
            nome = c.get("nome") or None
            if nome:
                cur.execute(INSERT_CLERO_SQL, (new_id, cargo, nome))

        # LOCAIS DE CULTO
        cur.execute(DELETE_LOCAIS_SQL, (new_id,))
        for l in parsed["locais_culto"]:
            l_lat, l_lon = geocode_local_record(l)
            row = {
                "paroquia_id": new_id,
                "nome_local": l.get("nome_local") or "",
                "endereco": l.get("endereco") or None,
                "cep": l.get("cep") or None,
                "cidade": l.get("cidade") or None,
                "uf": l.get("uf") or None,
                "email": l.get("email") or None,
                "telefones": (l.get("telefones") or None),
                "lat": l_lat,
                "lon": l_lon,
                "reitor": l.get("reitor") or None
            }
            cur.execute(INSERT_LOCAIS_SQL, row)

    conn.commit()
    return new_id

def main():
    if len(sys.argv) < 3:
        print("Uso: python ingest_arqrio.py <id_inicial> <id_final>")
        print("Ex.:  python ingest_arqrio.py 1 500")
        sys.exit(1)

    start_id = int(sys.argv[1])
    end_id = int(sys.argv[2])

    conn = psycopg2.connect(
        host=PGHOST, port=PGPORT, user=PGUSER, password=PGPASSWORD, dbname=PGDATABASE
    )
    ensure_schema(conn)

    total_ok = 0
    for pid in range(start_id, end_id + 1):
        try:
            html_resp = fetch_paroquia_html(pid)
            if html_resp:
                new_id = ingest_one(conn, pid, html_resp)
                if new_id:
                    total_ok += 1
                    print(f"[OK] fonte_id={pid} -> paroquia_id={new_id}")
                else:
                    print(f"[X ] fonte_id={pid} sem nome/parse útil")
            else:
                print(f"[--] fonte_id={pid} vazio/404")
        except Exception as e:
            print(f"[ERRO] fonte_id={pid}: {e}")
        finally:
            time.sleep(REQ_DELAY_SECONDS)

    conn.close()
    print(f"Fim. Inseridos/atualizados: {total_ok}")

if __name__ == "__main__":
    main()
