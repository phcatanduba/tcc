import React, { useEffect, useMemo, useRef, useState } from "react";
import { MapContainer, TileLayer, Marker, Popup, useMap } from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

// =================== UTIL ===================
const crossIcon = (color = "#2563eb") =>
  L.divIcon({
    className: "",
    html: `<div style="position:relative;width:16px;height:16px">
             <div style="position:absolute;left:7px;top:0;width:2px;height:16px;background:${color}"></div>
             <div style="position:absolute;left:0;top:7px;width:16px;height:2px;background:${color}"></div>
           </div>`
  });

function useParoquias(url) {
  const [data, setData] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await fetch(url);
        const text = await resp.text();
        const arr = await smartTransform(text);
        if (!cancelled) setData(arr);
      } catch (e) {
        console.warn("Falha no fetch, usando MOCK.", e);
        if (!cancelled) setData(MOCK_PAROQUIAS);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [url]);

  return { data, loading, error };
}

function FlyTo({ pos }) {
  const map = useMap();
  useEffect(() => { if (pos) map.flyTo(pos, 13, { duration: 0.7 }); }, [pos, map]);
  return null;
}

// =================== TRANSFORM ===================
function normalize(x){ return (x ?? "").toString().trim(); }
function num(x){ const n = Number(x); return Number.isFinite(n) ? n : null; }
async function smartTransform(inputText){
  const t = inputText.trim();
  // FeatureCollection
  if (t.startsWith("{") && t.includes("\"FeatureCollection\"")) {
    const gj = JSON.parse(t);
    return (gj.features||[]).map((f,i)=>mapFromProps(f.properties, f.geometry, i));
  }
  // Array JSON plano
  if (t.startsWith("[")) {
    const arr = JSON.parse(t);
    return arr.map((r,i)=>mapFromProps(r, r.geometry, i));
  }
  // NDJSON
  if (t.startsWith("{")) {
    const lines = t.split(/\r?\n/).map(s=>s.trim()).filter(Boolean);
    if (lines.every(l=>l.startsWith("{") && l.endsWith("}"))) {
      return lines.map((l,i)=>{ const o = JSON.parse(l); return mapFromProps(o.properties||o, o.geometry, i); });
    }
  }
  throw new Error("Formato de dados não reconhecido");
}

function mapFromProps(props={}, geometry=null, i=0){
  const id = normalize(props.id || String(i+1));
  const nome = normalize(props.nome || props.paroquia || props.titulo);
  const bairro = normalize(props.bairro || "");
  const cidade = normalize(props.cidade || "Rio de Janeiro");
  const estado = normalize(props.uf || props.estado || "RJ");
  const telefone = props.telefone ? normalize(props.telefone) : (Array.isArray(props.telefones)&&props.telefones[0] ? normalize(props.telefones[0]) : null);
  // coordenadas: assumimos lon/lat (GeoJSON), convertemos para [lat,lon]
  let lat = null, lon = null;
  if (geometry?.coordinates) { lon = num(geometry.coordinates[0]); lat = num(geometry.coordinates[1]); }
  else { lon = num(props.lon||props.lng||props.longitude); lat = num(props.lat||props.latitude); }
  return {
    id, nome, telefone,
    endereco: { bairro, cidade, estado },
    localizacao: { latitude: lat, longitude: lon }
  };
}

// =================== MOCK (fallback) ===================
const MOCK_PAROQUIAS = [
  { id:"1", nome:"Paróquia Cristo Redentor", telefone:"(21) 2558-5179", endereco:{ bairro:"Laranjeiras", cidade:"Rio de Janeiro", estado:"RJ" }, localizacao:{ latitude:-22.9393, longitude:-43.1925 } },
  { id:"2", nome:"Paróquia Cristo Rei", telefone:"(21) 2222-0000", endereco:{ bairro:"Vaz Lobo", cidade:"Rio de Janeiro", estado:"RJ" }, localizacao:{ latitude:-22.8405, longitude:-43.3340 } },
  { id:"3", nome:"Paróquia Cristo Ressuscitado", telefone:"(21) 2222-0001", endereco:{ bairro:"Padre Miguel", cidade:"Rio de Janeiro", estado:"RJ" }, localizacao:{ latitude:-22.875, longitude:-43.46 } }
];

// =================== ESTILOS (inline para 1 arquivo) ===================
const styles = {
  app:{ fontFamily:"system-ui,-apple-system,Segoe UI,Roboto,Ubuntu,Helvetica Neue,Arial,sans-serif", color:"#111" },
  header:{ position:"sticky", top:0, zIndex:10, background:"rgba(255,255,255,.9)", borderBottom:"1px solid #e5e7eb" },
  wrap:{ maxWidth:1200, margin:"0 auto", padding:"12px 16px" },
  h1:{ fontSize:18, margin:0, fontWeight:600 },
  main:{ maxWidth:1200, margin:"0 auto", padding:16, display:"grid", gridTemplateColumns:"360px 1fr", gap:16 },
  card:{ border:"1px solid #e5e7eb", borderRadius:12, background:"#fff" },
  content:{ padding:16 },
  label:{ display:"block", fontSize:12, color:"#6b7280", marginBottom:4 },
  input:{ width:"100%", border:"1px solid #e5e7eb", borderRadius:8, padding:"8px 10px" },
  row:{ display:"flex", gap:8 },
  btn:{ padding:"8px 10px", borderRadius:8, border:"1px solid #e5e7eb", background:"#fff", cursor:"pointer" },
  btnPrimary:{ padding:"8px 10px", borderRadius:8, border:"1px solid #2563eb", background:"#2563eb", color:"#fff", cursor:"pointer" },
  list:{ marginTop:8, maxHeight:300, overflow:"auto", paddingRight:4 },
  item:(active)=>({ padding:8, border:"1px solid #e5e7eb", borderRadius:8, marginBottom:8, cursor:"pointer", background: active?"#eff6ff":"#fff", outline: active?"2px solid #2563eb":"none" }),
  mapWrap:{ position:"relative", overflow:"hidden", borderRadius:12 },
  map:{ height:580, width:"100%" },
  legend:{ position:"absolute", left:12, bottom:12, background:"rgba(255,255,255,0.9)", borderRadius:12, boxShadow:"0 2px 8px rgba(0,0,0,.08)", padding:"6px 10px", fontSize:12, color:"#374151" }
};

// =================== APP ===================
export default function App(){
  const { data } = useParoquias("./data/paroquias.txt"); // coloque seu arquivo público aqui
  const [query, setQuery] = useState("");
  const [bairro, setBairro] = useState("");
  const [selected, setSelected] = useState(null);

  const items = useMemo(()=>{
    const src = (data && data.length? data : MOCK_PAROQUIAS);
    return src.filter(p=>{
      const qOK = p.nome.toLowerCase().includes(query.toLowerCase());
      const bOK = bairro ? (p.endereco?.bairro||"").toLowerCase().includes(bairro.toLowerCase()) : true;
      return qOK && bOK;
    });
  },[data, query, bairro]);

  const center = useMemo(()=>{
    if (selected) return [selected.localizacao.latitude, selected.localizacao.longitude];
    // centro RJ
    return [-22.9083, -43.1964];
  },[selected]);

  return (
    <div style={styles.app}>
      <header style={styles.header}><div style={styles.wrap}><h1 style={styles.h1}>Mapa Interativo de Paróquias – Arquidiocese do Rio</h1></div></header>

      <main style={styles.main}>
        {/* Sidebar */}
        <section style={styles.card}>
          <div style={styles.content}>
            <div style={{ fontSize:12, color:"#374151", fontWeight:600, marginBottom:8 }}>Busca e filtros</div>
            <div style={{ marginBottom:12 }}>
              <label style={styles.label}>Nome da paróquia</label>
              <input style={styles.input} placeholder="Ex.: Santo Antônio" value={query} onChange={e=>setQuery(e.target.value)} />
            </div>
            <div style={{ marginBottom:12 }}>
              <label style={styles.label}>Bairro</label>
              <input style={styles.input} placeholder="Ex.: Centro, Glória" value={bairro} onChange={e=>setBairro(e.target.value)} />
            </div>
            <div style={{ ...styles.row, marginBottom:12 }}>
              <button style={styles.btn} onClick={()=>{ setQuery(""); setBairro(""); setSelected(null); }}>Limpar</button>
              <button style={styles.btnPrimary} onClick={()=>{ /* apenas efeito visual */ }}>Aplicar</button>
            </div>
            <div style={{ paddingTop:8, borderTop:"1px solid #e5e7eb" }}>
              <p style={{ fontSize:12, color:"#6b7280" }}>Encontradas: <span style={{ fontWeight:600 }}>{items.length}</span></p>
              <ul style={styles.list}>
                {items.map(p=> (
                  <li key={p.id} style={styles.item(selected?.id===p.id)} onClick={()=> setSelected(p)}>
                    <div style={{ fontSize:14, fontWeight:600 }}>{p.nome}</div>
                    <div style={{ fontSize:12, color:"#6b7280" }}>{p.endereco?.bairro} · {p.endereco?.cidade}/{p.endereco?.estado}</div>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </section>

        {/* Map */}
        <section style={styles.card}>
          <div style={styles.mapWrap}>
            <MapContainer center={center} zoom={12} scrollWheelZoom style={styles.map}>
              <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" attribution="&copy; OpenStreetMap contributors"/>
              {items.map(p => (
                <Marker key={p.id}
                  position={[p.localizacao.latitude, p.localizacao.longitude]}
                  icon={crossIcon(selected?.id===p.id?"#1d4ed8":"#2563eb")}
                  eventHandlers={{ click: ()=> setSelected(p) }}
                >
                  <Popup>
                    <div style={{ display:"grid", gap:4 }}>
                      <div style={{ fontWeight:600 }}>{p.nome}</div>
                      <div style={{ fontSize:12 }}>{p.endereco?.bairro} · {p.endereco?.cidade}/{p.endereco?.estado}</div>
                      {p.telefone && <div style={{ fontSize:12 }}>Tel.: {p.telefone}</div>}
                    </div>
                  </Popup>
                </Marker>
              ))}
              {selected && <FlyTo pos={[selected.localizacao.latitude, selected.localizacao.longitude]} />}
            </MapContainer>
            <div style={styles.legend}>Leaflet · OpenStreetMap contributors</div>
          </div>
        </section>
      </main>
    </div>
  );
}
