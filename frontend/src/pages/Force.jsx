import React, { useEffect, useState } from "react";
import { api } from "../api";

const CELLS = ["写前余量", "落点有无", "急冷标记", "余量现值", "最高降幅"];

function fmt(v) {
  if (v === null || v === undefined) return "空";
  return String(v);
}

export default function Force() {
  const [data, setData] = useState(null);
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/急冷").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);

  const run = async (path, body) => {
    setErr("");
    try {
      const d = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
      setLast(d);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };

  const c = data?.急冷 || {};
  const cells = data?.核对 || {};
  const at = last?.核算 || {};
  const half = c.pending === "是" || c.state === "进行中";

  return (
    <div>
      <h1>急冷</h1>
      <p className="lead">
        一次只听一种，由温规页选定。听打断：急冷成功则本笔许写失败/回退，落点不留急冷子，
        余量回写前。听先完成：许写成功后，急冷只改探温/风扇/标记，不撤落点、不补预算。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="grid">
        <div className="card"><h2>急冷标记</h2><div className="metric">{c.forced ?? "-"}</div></div>
        <div className="card"><h2>风扇</h2><div className="metric">{c.fan ?? "-"}</div></div>
        <div className="card"><h2>剩余秒</h2><div className="metric">{c.remain_sec ?? "-"}</div></div>
        <div className="card"><h2>急冷态</h2><div className="metric">{c.state ?? "-"}</div></div>
      </div>
      <div className="row">
        <button className="primary" onClick={() => run("/急冷", {})}>执行急冷</button>
        <button onClick={() => run("/急冷/半截", {})}>半截开拍</button>
        <button onClick={() => run("/急冷/确认", {})}>确认成功</button>
        <button onClick={() => run("/急冷/中止", {})}>半截失败</button>
        <button onClick={load}>刷新</button>
      </div>

      <div className="card" style={{ marginTop: 12 }}>
        <h2>拍后五格</h2>
        <table>
          <thead><tr><th>格</th><th>现值</th><th>本次动作</th></tr></thead>
          <tbody>
            {CELLS.map((k) => (
              <tr key={k}>
                <td>{k}</td>
                <td>{fmt(cells[k])}</td>
                <td>{fmt(at[k])}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="muted" style={{ marginTop: 8 }}>
          听法 {data?.听法 || "-"} · 最高 {fmt(data?.最高)} · 档位 {data?.档位 ?? "-"}
          {last?.档位前 && last?.档位 && last.档位 !== last.档位前 ? `（前 ${last.档位前}）` : ""}
          {half ? " · 半截未确认" : ""}
        </div>
      </div>

      {last && (
        <div className="card" style={{ marginTop: 12 }}>
          <h2>本次结果</h2>
          <div className={last.状态 === "失败" ? "bad" : "ok"}>状态 {last.状态}</div>
          {last.打断 && (
            <div className="muted">
              打断：{last.打断.payload} · 余量 {last.打断.budget_after}→{last.打断.left} ·
              落点 {last.打断.landing_before || "空"}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
