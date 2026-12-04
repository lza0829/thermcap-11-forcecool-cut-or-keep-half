import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Verify() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/烫核").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  return (
    <div>
      <h1>烫核</h1>
      <p className="lead">
        探温、档位、预算、冷却、落点、打断投影放在一屏。投影须跟出所听落点结论，
        不另起真源。听法由温规页一次只听一种。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="grid">
        <div className="card"><h2>档位</h2><div className="metric">{data?.档位 ?? "-"}</div></div>
        <div className="card"><h2>最高℃</h2><div className="metric">{data?.最高?.toFixed?.(1) ?? "-"}</div></div>
        <div className="card"><h2>预算</h2><div className="metric">{data?.预算 ? `${data.预算[0]}/${data.预算[1]}` : "-"}</div></div>
        <div className="card"><h2>落点</h2><div className="metric">{data?.落点 ?? "空"}</div></div>
        <div className="card"><h2>听法</h2><div className="metric">{data?.听法 ?? "-"}</div></div>
      </div>
      <div className="card" style={{ marginTop: 12 }}>
        <h2>投影</h2>
        <table>
          <thead><tr><th>种类</th><th>投影</th><th>时间</th></tr></thead>
          <tbody>
            {(data?.投影 || []).map((r) => (
              <tr key={r.id}><td>{r.kind}</td><td>{r.projection}</td><td>{r.at}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row"><button onClick={load}>刷新烫核</button></div>
    </div>
  );
}
