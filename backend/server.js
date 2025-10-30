import 'dotenv/config';
import express from 'express';
import cors from 'cors';
import { Pool } from 'pg';

const app = express();
app.use(cors());
app.use(express.json());

// ---- Conexão PG ----
const connectionString = process.env.DATABASE_URL || undefined;
const pool = new Pool(
  connectionString
    ? { connectionString, application_name: 'api-paroquias-geojson' }
    : {
        host: process.env.PGHOST || 'localhost',
        port: Number(process.env.PGPORT || 5432),
        user: process.env.PGUSER || 'phuser',
        password: process.env.PGPASSWORD || 'semprevirgemmaria',
        database: process.env.PGDATABASE || 'paroquiasdb',
        application_name: 'api-paroquias-geojson'
      }
);

// ---- Utils ----
const isFiniteNumber = (n) => typeof n === 'number' && Number.isFinite(n);

function parseBbox(bboxStr) {
  if (!bboxStr) return null;
  const parts = bboxStr.split(',').map((x) => Number(x.trim()));
  if (parts.length !== 4 || parts.some((x) => !isFiniteNumber(x))) return null;
  const [minLon, minLat, maxLon, maxLat] = parts;
  if (
    minLon < -180 || minLon > 180 ||
    maxLon < -180 || maxLon > 180 ||
    minLat < -90  || minLat > 90  ||
    maxLat < -90  || maxLat > 90
  ) return null;
  if (minLon >= maxLon || minLat >= maxLat) return null;
  return { minLon, minLat, maxLon, maxLat };
}

function featureCollection(rows, mapProps = (r) => r) {
  return {
    type: 'FeatureCollection',
    features: rows.map((r) => ({
      type: 'Feature',
      geometry: r.geometry, // já vem como JSON do ST_AsGeoJSON
      properties: mapProps(r)
    }))
  };
}

// ---- Rotas ----

app.get('/health', async (_req, res) => {
  try {
    const r = await pool.query('SELECT 1 AS ok');
    res.json({ ok: true, db: r.rows[0].ok === 1 });
  } catch (e) {
    res.status(500).json({ ok: false, error: e.message });
  }
});

/**
 * GET /paroquias?bbox=minLon,minLat,maxLon,maxLat&limit=500
 * Retorna FeatureCollection das paróquias dentro do bbox.
 */
app.get('/paroquias', async (req, res) => {
  try {
    const bbox = parseBbox(req.query.bbox);
    const limit = Math.min(Number(req.query.limit || 500), 5000);

    if (!bbox) {
      return res.status(400).json({ error: 'Parâmetro bbox inválido. Use: bbox=minLon,minLat,maxLon,maxLat' });
    }

    const { minLon, minLat, maxLon, maxLat } = bbox;

    // geom foi criado como GEOGRAPHY. Para bbox, convertemos para GEOMETRY.
    const sql = `
      SELECT
        id, nome, endereco, cep, cidade, uf, email, telefones,
        ST_AsGeoJSON(geom)::json AS geometry
      FROM paroquias
      WHERE geom IS NOT NULL
        AND (geom::geometry && ST_MakeEnvelope($1, $2, $3, $4, 4326))
      LIMIT $5;
    `;

    const { rows } = await pool.query(sql, [minLon, minLat, maxLon, maxLat, limit]);

    const fc = featureCollection(rows, (r) => ({
      id: r.id,
      nome: r.nome,
      endereco: r.endereco,
      cep: r.cep,
      cidade: r.cidade,
      uf: r.uf,
      email: r.email,
      telefones: r.telefones
    }));

    res.json(fc);
  } catch (e) {
    console.error(e);
    res.status(500).json({ error: 'Erro ao consultar bbox' });
  }
});

/**
 * GET /paroquias/nearby?lat=-22.90&lon=-43.17&raio=3000&limit=50
 * Retorna paróquias dentro de um raio (metros), ordenadas por distância.
 */
app.get('/paroquias/nearby', async (req, res) => {
  try {
    const lat = Number(req.query.lat);
    const lon = Number(req.query.lon);
    const raio = Math.min(Number(req.query.raio || 3000), 20000); // evita abusos
    const limit = Math.min(Number(req.query.limit || 50), 500);

    if (![lat, lon, raio].every(isFiniteNumber)) {
      return res.status(400).json({ error: 'Parâmetros inválidos. Use lat, lon e raio (metros).' });
    }

    const sql = `
      WITH me AS (
        SELECT ST_SetSRID(ST_MakePoint($2, $1), 4326)::geography AS g
      )
      SELECT
        p.id, p.nome, p.endereco, p.cep, p.cidade, p.uf, p.email, p.telefones,
        ST_AsGeoJSON(p.geom)::json AS geometry,
        round(ST_Distance(p.geom, me.g))::int AS dist_m
      FROM paroquias p, me
      WHERE p.geom IS NOT NULL
        AND ST_DWithin(p.geom, me.g, $3)
      ORDER BY dist_m
      LIMIT $4;
    `;

    const { rows } = await pool.query(sql, [lat, lon, raio, limit]);

    const fc = featureCollection(rows, (r) => ({
      id: r.id,
      nome: r.nome,
      endereco: r.endereco,
      cep: r.cep,
      cidade: r.cidade,
      uf: r.uf,
      email: r.email,
      telefones: r.telefones,
      dist_m: r.dist_m
    }));

    res.json(fc);
  } catch (e) {
    console.error(e);
    res.status(500).json({ error: 'Erro ao consultar nearby' });
  }
});

/**
 * GET /paroquias/search?q=cathedral&limit=50
 * Busca por nome/cidade (usa ILIKE simples; com pg_trgm fica melhor).
 */
app.get('/paroquias/search', async (req, res) => {
  try {
    const q = String(req.query.q || '').trim();
    const limit = Math.min(Number(req.query.limit || 50), 500);
    if (!q || q.length < 2) {
      return res.status(400).json({ error: 'Forneça q (mínimo 2 caracteres).' });
    }

    const sql = `
      SELECT
        id, nome, endereco, cep, cidade, uf, email, telefones,
        ST_AsGeoJSON(geom)::json AS geometry
      FROM paroquias
      WHERE geom IS NOT NULL
        AND (nome ILIKE '%' || $1 || '%' OR cidade ILIKE '%' || $1 || '%')
      ORDER BY nome
      LIMIT $2;
    `;

    const { rows } = await pool.query(sql, [q, limit]);

    const fc = featureCollection(rows, (r) => ({
      id: r.id,
      nome: r.nome,
      endereco: r.endereco,
      cep: r.cep,
      cidade: r.cidade,
      uf: r.uf,
      email: r.email,
      telefones: r.telefones
    }));

    res.json(fc);
  } catch (e) {
    console.error(e);
    res.status(500).json({ error: 'Erro ao pesquisar' });
  }
});

/**
 * GET /paroquias/:id
 * Retorna a paróquia (Feature) + um resumo dos locais de culto (count).
 */
app.get('/paroquias/:id', async (req, res) => {
  try {
    const id = Number(req.params.id);
    if (!isFiniteNumber(id)) return res.status(400).json({ error: 'id inválido' });

    const sqlParoquia = `
      SELECT
        id, nome, endereco, cep, cidade, uf, email, telefones,
        ST_AsGeoJSON(geom)::json AS geometry
      FROM paroquias;
    `;
    const sqlClero = `
      SELECT cargo, nome
      FROM clero
      ORDER BY cargo NULLS LAST, nome;
    `;
    const sqlLocaisCount = `
      SELECT COUNT(*)::int AS total
      FROM locais_culto;
    `;

    const [p, c, lc] = await Promise.all([
      pool.query(sqlParoquia),
      pool.query(sqlClero),
      pool.query(sqlLocaisCount)
    ]);

    if (p.rowCount === 0) return res.status(404).json({ error: 'Paróquia não encontrada' });

    const row = p.rows[0];
    const feature = {
      type: 'Feature',
      geometry: row.geometry,
      properties: {
        id: row.id,
        nome: row.nome,
        endereco: row.endereco,
        cep: row.cep,
        cidade: row.cidade,
        uf: row.uf,
        email: row.email,
        telefones: row.telefones,
        clero: c.rows,
        locais_culto_total: lc.rows[0].total
      }
    };
    res.json(p.rows);
  } catch (e) {
    console.error(e);
    res.status(500).json({ error: 'Erro ao carregar paróquia' });
  }
});

/**
 * GET /paroquias/:id/locais
 * Retorna FeatureCollection dos locais de culto da paróquia.
 */
app.get('/paroquias/:id/locais', async (req, res) => {
  try {
    const id = Number(req.params.id);
    if (!isFiniteNumber(id)) return res.status(400).json({ error: 'id inválido' });

    const sql = `
      SELECT
        id, nome_local, endereco, cep, cidade, uf, email, telefones, reitor,
        ST_AsGeoJSON(geom)::json AS geometry
      FROM locais_culto
      WHERE paroquia_id = $1 AND geom IS NOT NULL;
    `;

    const { rows } = await pool.query(sql, [id]);

    const fc = featureCollection(rows, (r) => ({
      id: r.id,
      nome_local: r.nome_local,
      endereco: r.endereco,
      cep: r.cep,
      cidade: r.cidade,
      uf: r.uf,
      email: r.email,
      telefones: r.telefones,
      reitor: r.reitor
    }));

    res.json(fc);
  } catch (e) {
    console.error(e);
    res.status(500).json({ error: 'Erro ao carregar locais de culto' });
  }
});

// ---- Start ----
const PORT = Number(process.env.PORT || 3000);
app.listen(PORT, () => {
  console.log(`API rodando em http://localhost:${PORT}`);
});
