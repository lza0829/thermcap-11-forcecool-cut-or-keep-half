import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Trail() {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/烫迹").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const events = data?.事件 || [];
  return (
    <div>
      <h1>烫迹</h1>
      <p className="lead">
        升档、降档、许写、加压、急冷事件流水。听打断侧须有可核的「急冷打断」句，
        普通冷却滴答（常冷11甲）不得冒充急冷入口。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="card">
        <table>
          <thead><tr><th>种类</th><th>详情</th><th>时间</th></tr></thead>
          <tbody>
            {events.map((r) => (
              <tr key={r.id} className={r.kind === "急冷打断" ? "bad" : ""}>
                <td>{r.kind}</td><td>{r.detail}</td><td>{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="muted" style={{ marginTop: 8 }}>听法 {data?.听法 || "-"}</div>
      <div className="row"><button onClick={load}>刷新</button></div>
    </div>
  );
}
