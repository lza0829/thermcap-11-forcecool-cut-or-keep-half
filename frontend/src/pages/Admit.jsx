import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Admit() {
  const [data, setData] = useState(null);
  const [payload, setPayload] = useState("急冷子");
  const [last, setLast] = useState(null);
  const [err, setErr] = useState("");
  const load = () => api("/许写").then(setData).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);
  const submit = async () => {
    setErr("");
    try {
      const r = await api("/许写", { method: "POST", body: JSON.stringify({ payload }) });
      setLast(r);
      await load();
    } catch (e) {
      setErr(String(e.message || e));
    }
  };
  const interrupted = last && String(last.结果).startsWith("失败");
  return (
    <div>
      <h1>许写</h1>
      <p className="lead">
        按按下时档位与余量口径落点扣点。同拍急冷若先成或半截，本笔许写必须失败/回退：
        落点不留下急冷子，余量回写前。
      </p>
      {err && <div className="err">{err}</div>}
      <div className="row">
        <input value={payload} onChange={(e) => setPayload(e.target.value)} />
        <button className="primary" onClick={submit}>申请许写</button>
        <button onClick={load}>刷新</button>
      </div>
      {last && (
        <div className="card">
          <h2>最近回执</h2>
          <div className={String(last.结果).startsWith("成功") ? "ok" : "bad"}>{last.结果}</div>
          <div className="muted">
            档位 {last.档位} · 预算余 {last.预算余} · 听法 {last.听法 || "-"}
            {last.打断 === "是" ? " · 急冷打断" : ""}
            {interrupted ? " · 落点未改、余量未扣" : ""}
          </div>
        </div>
      )}
      <div className="card" style={{ marginTop: 12 }}>
        <h2>落点（{data?.落点有无 || "-"}）</h2>
        <table>
          <thead><tr><th>键</th><th>值</th></tr></thead>
          <tbody>
            {(data?.落点 || []).map((r) => <tr key={r.key}><td>{r.key}</td><td>{r.value}</td></tr>)}
            {data && (data.落点 || []).length === 0 && (
              <tr><td colSpan={2} className="muted">落点为空</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="card" style={{ marginTop: 12 }}>
        <h2>回执列表</h2>
        <table>
          <thead>
            <tr>
              <th>结果</th><th>载荷</th><th>所见档</th>
              <th>写前余量</th><th>预算后</th><th>打断</th><th>时间</th>
            </tr>
          </thead>
          <tbody>
            {(data?.回执 || []).map((r) => (
              <tr key={r.id}>
                <td className={r.interrupted === "是" ? "bad" : ""}>{r.result}</td>
                <td>{r.payload}</td>
                <td>{r.tier_seen}</td>
                <td>{r.budget_before}</td>
                <td>{r.budget_after}</td>
                <td>{r.interrupted}</td>
                <td>{r.at}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
