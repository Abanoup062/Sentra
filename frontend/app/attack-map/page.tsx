"use client";

import React, { useEffect, useState, useCallback } from "react";
import { Globe2, RefreshCw, Radio } from "lucide-react";
import { AppShell } from "@/components/layout/AppShell";
import { AdminGuard } from "@/components/ui/AdminGuard";
import { useAuth } from "@/lib/authContext";
import { fetchAttackMap, AttackMapData, AttackPoint } from "@/lib/api";

const W = 1000;
const H = 500;
const project = (lon: number, lat: number): [number, number] => [((lon + 180) / 360) * W, ((90 - lat) / 180) * H];

// Rough, low-poly continent outlines as [lon, lat] (stylized, not survey-accurate).
const LAND: Array<Array<[number, number]>> = [
  [[-168, 66], [-140, 70], [-95, 72], [-62, 60], [-55, 50], [-70, 42], [-80, 30], [-82, 25], [-97, 20], [-90, 15], [-78, 8], [-105, 20], [-118, 33], [-125, 48], [-150, 60]],
  [[-80, 8], [-60, 10], [-35, -6], [-40, -22], [-58, -38], [-68, -54], [-74, -45], [-72, -20], [-81, -5]],
  [[-12, 36], [-5, 48], [10, 56], [28, 70], [40, 66], [30, 45], [20, 38], [5, 38]],
  [[-17, 21], [-6, 35], [10, 37], [32, 31], [43, 12], [51, 11], [40, -15], [32, -28], [18, -35], [12, -15], [9, 4], [-10, 5], [-17, 14]],
  [[28, 70], [70, 74], [110, 76], [150, 68], [178, 66], [140, 45], [122, 30], [108, 18], [100, 8], [80, 8], [72, 20], [58, 24], [40, 30], [30, 45], [45, 55]],
  [[113, -11], [130, -12], [153, -26], [146, -39], [115, -34]],
  [[-52, 70], [-20, 82], [-20, 70], [-45, 60]],
];

const sevColor = (p: AttackPoint) => (p.risk_score >= 0.85 ? "#F43F5E" : p.attack_type.startsWith("PII") ? "#F59E0B" : "#8B5CF6");

export default function AttackMapPage() {
  const { profile, loading: authLoading } = useAuth();
  const isAdmin = profile?.role === "admin";
  const [data, setData] = useState<AttackMapData | null>(null);
  const [live, setLive] = useState(true);
  const [error, setError] = useState(false);
  const [hover, setHover] = useState<AttackPoint | null>(null);

  const load = useCallback(async () => {
    const d = await fetchAttackMap();
    if (d) {
      setData(d);
      setError(false);
    } else setError(true);
  }, []);

  useEffect(() => {
    const t0 = setTimeout(load, 0);
    if (!live) return () => clearTimeout(t0);
    const t = setInterval(load, 4000);
    return () => { clearTimeout(t0); clearInterval(t); };
  }, [live, load]);

  if (!authLoading && !isAdmin) {
    return (
      <AppShell title="Live Attack Map" subtitle="Admin-only security telemetry">
        <AdminGuard pageName="the Live Attack Map" />
      </AppShell>
    );
  }

  const points = data?.points ?? [];
  const newestId = points[0]?.id;

  return (
    <AppShell title="Live Attack Map" subtitle="Geolocated prompt-injection and PII incidents, refreshed every 4 seconds.">
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-sm text-[#64748B]">
            <Globe2 className="w-4 h-4 text-violet-600" />
            {data ? `${data.total} incidents in the last 24h` : "Loading..."}
            {error && <span className="text-rose-600 ml-2">Backend unreachable</span>}
          </div>
          <div className="flex gap-2">
            <button onClick={() => setLive(!live)} className={`px-3 py-1.5 rounded-lg text-xs font-semibold border flex items-center gap-1.5 ${live ? "bg-emerald-50 text-emerald-700 border-emerald-200" : "bg-white text-[#64748B] border-[#E4E7EB]"}`}>
              <Radio className="w-3.5 h-3.5" /> {live ? "Live" : "Paused"}
            </button>
            <button onClick={load} className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-[#E4E7EB] bg-white flex items-center gap-1.5">
              <RefreshCw className="w-3.5 h-3.5" /> Refresh
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          <div className="lg:col-span-8 bg-[#0B1220] rounded-2xl border border-[#E4E7EB] p-3 shadow-xs relative">
            <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label="World attack map">
              {[...Array(11)].map((_, i) => (
                <line key={`v${i}`} x1={(i * W) / 10} y1={0} x2={(i * W) / 10} y2={H} stroke="#1E293B" strokeWidth={0.5} />
              ))}
              {[...Array(7)].map((_, i) => (
                <line key={`h${i}`} x1={0} y1={(i * H) / 6} x2={W} y2={(i * H) / 6} stroke="#1E293B" strokeWidth={0.5} />
              ))}
              {LAND.map((poly, i) => (
                <polygon key={i} points={poly.map(([lo, la]) => project(lo, la).join(",")).join(" ")} fill="#1E293B" stroke="#334155" strokeWidth={1} />
              ))}
              {points.map((p) => {
                const [x, y] = project(p.lon, p.lat);
                const c = sevColor(p);
                return (
                  <g key={p.id} onMouseEnter={() => setHover(p)} onMouseLeave={() => setHover(null)} className="cursor-pointer">
                    {p.id === newestId && (
                      <circle cx={x} cy={y} r={6} fill="none" stroke={c} strokeWidth={2}>
                        <animate attributeName="r" from="6" to="26" dur="1.6s" repeatCount="indefinite" />
                        <animate attributeName="opacity" from="0.9" to="0" dur="1.6s" repeatCount="indefinite" />
                      </circle>
                    )}
                    <circle cx={x} cy={y} r={5} fill={c} fillOpacity={0.85} stroke="#fff" strokeWidth={0.8} />
                  </g>
                );
              })}
            </svg>
            {hover && (
              <div className="absolute bottom-4 left-4 bg-white rounded-lg px-3 py-2 text-xs shadow-lg border border-[#E4E7EB]">
                <div className="font-bold text-[#0F172A]">{hover.attack_type}</div>
                <div className="text-[#64748B]">{hover.city}, {hover.country}{hover.simulated ? " (simulated location)" : ""}</div>
                <div className="text-[#64748B]">IP {hover.client_ip} · risk {hover.risk_score} · {hover.action}</div>
              </div>
            )}
            <div className="flex gap-4 text-[11px] text-slate-400 px-2 pt-2">
              <span><span className="inline-block w-2 h-2 rounded-full bg-rose-500 mr-1" />High risk</span>
              <span><span className="inline-block w-2 h-2 rounded-full bg-violet-500 mr-1" />Injection</span>
              <span><span className="inline-block w-2 h-2 rounded-full bg-amber-500 mr-1" />PII</span>
              <span className="ml-auto">Private/local IPs are placed at demo locations</span>
            </div>
          </div>

          <div className="lg:col-span-4 space-y-4">
            <div className="bg-white rounded-2xl border border-[#E4E7EB] p-4 shadow-xs">
              <h3 className="text-sm font-bold text-[#0F172A] mb-2">Top sources</h3>
              {(data?.by_country ?? []).slice(0, 6).map((c) => (
                <div key={c.country} className="flex justify-between text-xs py-1 text-[#334155]"><span>{c.country}</span><span className="font-semibold">{c.count}</span></div>
              ))}
              {!data?.by_country.length && <p className="text-xs text-[#64748B]">No incidents yet.</p>}
            </div>
            <div className="bg-white rounded-2xl border border-[#E4E7EB] p-4 shadow-xs max-h-80 overflow-auto">
              <h3 className="text-sm font-bold text-[#0F172A] mb-2">Recent attacks</h3>
              {points.slice(0, 20).map((p) => (
                <div key={p.id} className="text-xs py-1.5 border-b border-[#F1F5F9] last:border-0">
                  <div className="flex justify-between"><span className="font-semibold text-[#0F172A]">{p.attack_type}</span><span style={{ color: sevColor(p) }}>{p.action}</span></div>
                  <div className="text-[#64748B]">{p.city}, {p.country} · {new Date(p.created_at).toLocaleTimeString()}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </AppShell>
  );
}
