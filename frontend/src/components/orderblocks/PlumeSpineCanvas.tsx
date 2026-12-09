"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { PulseDot, SectorSummary } from "./VolumeLadderTile";

interface PlumeSpineCanvasProps {
  dots: PulseDot[];
  sectors: SectorSummary[];
  nBull: number;
  nBear: number;
  totalScanned: number;
  selectedCount: number;
  topBullSector?: SectorSummary | null;
  topBearSector?: SectorSummary | null;
  activeSector: string;
  hoveredTicker: string | null;
  hoveredSector: string | null;
  onSelectSector: (sector: string) => void;
  onHoverSector: (sector: string | null) => void;
  onHoverTicker: (ticker: string | null) => void;
  onSelectTicker: (ticker: string) => void;
  bullBandPct?: number; // 0..100 vertical split for bull/bear mosaic alignment
}

function useIsDarkMode() {
  const [dark, setDark] = useState(true);
  useEffect(() => {
    const check = () => setDark(document.documentElement.classList.contains("dark"));
    check();
    const obs = new MutationObserver(check);
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}

export function PlumeSpineCanvas({
  dots,
  sectors,
  nBull,
  nBear,
  totalScanned,
  selectedCount,
  topBullSector,
  topBearSector,
  activeSector,
  hoveredTicker,
  hoveredSector,
  onSelectSector,
  onHoverSector,
  onHoverTicker,
  onSelectTicker,
}: PlumeSpineCanvasProps) {
  const isDark = useIsDarkMode();
  const pulseCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const plumeCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const [pulseHitDots, setPulseHitDots] = useState<
    { ticker: string; x: number; y: number; r: number; chg: number; sector: string }[]
  >([]);

  const sortedDots = useMemo(
    () => [...dots].sort((a, b) => b.chg_pct - a.chg_pct),
    [dots],
  );

  const bullSectors = useMemo(
    () => sectors.filter((s) => s.avg_chg_pct > 0).slice(0, 12),
    [sectors],
  );
  const bearSectors = useMemo(
    () => sectors.filter((s) => s.avg_chg_pct <= 0).slice(-8),
    [sectors],
  );

  // Render Top Market Pulse Beeswarm Canvas
  useEffect(() => {
    const canvas = pulseCanvasRef.current;
    if (!canvas) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const W = 440;
    const H = 74;
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    const bullCol = isDark ? "25,229,140" : "14,159,99";
    const bullHi = isDark ? "124,255,196" : "8,122,74";
    const bearCol = isDark ? "255,59,92" : "226,61,79";
    const bearHi = isDark ? "255,154,168" : "194,29,60";
    const axisCol = isDark ? "rgba(232,241,255,0.42)" : "rgba(28,38,64,0.45)";
    const textCol = isDark ? "rgba(154,168,189,0.8)" : "rgba(67,79,99,0.85)";

    const maxAbs = Math.max(2, ...dots.map((d) => Math.abs(d.chg_pct)));
    const scaleR = [2, 3, 4, 5, 6, 8, 10].find((r) => r >= maxAbs * 0.92) || Math.ceil(maxAbs);
    const padX = 28;
    const x0 = padX;
    const x1 = W - padX;
    const xOf = (v: number) => x0 + ((Math.max(-scaleR, Math.min(scaleR, v)) + scaleR) / (2 * scaleR)) * (x1 - x0);
    const xz = xOf(0);
    const ratio = Math.max(0.32, Math.min(0.68, nBull / Math.max(1, nBull + nBear)));
    const ys = Math.round(14 + (H - 22) * ratio);

    // Soft side glows
    const gBull = ctx.createRadialGradient(xz + 65, ys * 0.55, 0, xz + 65, ys * 0.55, 130);
    gBull.addColorStop(0, `rgba(${bullCol},0.13)`);
    gBull.addColorStop(1, `rgba(${bullCol},0)`);
    ctx.fillStyle = gBull;
    ctx.fillRect(0, 0, W, ys);

    const gBear = ctx.createRadialGradient(xz - 65, ys + (H - ys) * 0.45, 0, xz - 65, ys + (H - ys) * 0.45, 130);
    gBear.addColorStop(0, `rgba(${bearCol},0.13)`);
    gBear.addColorStop(1, `rgba(${bearCol},0)`);
    ctx.fillStyle = gBear;
    ctx.fillRect(0, ys, W, H - ys);

    // Horizontal breadth split line & vertical zero axis
    ctx.fillStyle = axisCol;
    ctx.fillRect(x0, ys - 0.5, x1 - x0, 1);
    const step = scaleR > 5 ? 2 : 1;
    for (let v = -scaleR; v <= scaleR; v += step) {
      if (v === 0) continue;
      ctx.fillRect(Math.round(xOf(v)), ys - 2, 1, 4);
    }

    const zg = ctx.createLinearGradient(0, 0, 0, H);
    zg.addColorStop(0, isDark ? "rgba(232,241,255,0)" : "rgba(28,38,64,0)");
    zg.addColorStop(0.5, isDark ? "rgba(232,241,255,0.85)" : "rgba(28,38,64,0.75)");
    zg.addColorStop(1, isDark ? "rgba(232,241,255,0)" : "rgba(28,38,64,0)");
    ctx.fillStyle = zg;
    ctx.fillRect(xz - 0.6, 4, 1.2, H - 8);

    // End labels (-R% / +R%)
    ctx.font = "600 9px monospace";
    ctx.fillStyle = textCol;
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    ctx.fillText(`-${scaleR}%`, x0 - 3, ys);
    ctx.textAlign = "left";
    ctx.fillText(`+${scaleR}%`, x1 + 3, ys);

    // Beeswarm placement
    const placed: { d: PulseDot; x: number; y: number; r: number }[] = [];
    const sortedX = [...dots]
      .map((d) => ({ d, x: xOf(d.chg_pct) }))
      .sort((a, b) => a.x - b.x);
    const sidePlaced: { BULL: typeof placed; BEAR: typeof placed } = { BULL: [], BEAR: [] };

    for (const item of sortedX) {
      const s = item.d;
      const sideSign = s.side === "BULL" ? 1 : -1;
      const r = s.is_hero ? 3.2 : s.is_selected ? 2.5 : 1.7;
      const list = sidePlaced[s.side];
      let off = r + 1.8;
      for (let guard = 0; guard < 180; guard++) {
        const cy = ys - sideSign * off;
        let hit = false;
        for (let i = list.length - 1; i >= 0; i--) {
          const o = list[i];
          const dx = item.x - o.x;
          if (dx > 8) break;
          const dy = o.y - cy;
          const rr = o.r + r + 0.6;
          if (dx * dx + dy * dy < rr * rr) {
            hit = true;
            break;
          }
        }
        if (!hit) break;
        off += 0.65;
      }
      const cy = Math.max(4, Math.min(H - 4, ys - sideSign * off));
      const entry = { d: s, x: item.x, y: cy, r };
      list.push(entry);
      placed.push(entry);
    }

    // Momentum streaks & dots
    for (const p of placed) {
      const s = p.d;
      const rgb = s.side === "BULL" ? bullCol : bearCol;
      const hi = s.side === "BULL" ? bullHi : bearHi;
      const isLit = hoveredTicker === s.ticker || (hoveredSector && s.sector === hoveredSector);

      if (Math.abs(s.chg_pct) >= 1.2) {
        const L = Math.min(34, 0.35 * Math.abs(p.x - xz));
        const dir = Math.sign(s.chg_pct);
        const xa = p.x - dir * L;
        const g = ctx.createLinearGradient(xa, 0, p.x, 0);
        g.addColorStop(0, `rgba(${rgb},0)`);
        g.addColorStop(1, `rgba(${rgb},${s.is_selected ? 0.5 : 0.25})`);
        ctx.fillStyle = g;
        ctx.fillRect(Math.min(xa, p.x), p.y - p.r * 0.45, L, p.r * 0.9);
      }

      ctx.beginPath();
      ctx.arc(p.x, p.y, isLit ? p.r + 1.3 : p.r, 0, Math.PI * 2);
      if (isLit) {
        ctx.fillStyle = isDark ? "#FFFFFF" : "#0F172A";
        ctx.fill();
        ctx.strokeStyle = `rgb(${hi})`;
        ctx.lineWidth = 1.5;
        ctx.stroke();
      } else if (s.is_hero) {
        ctx.fillStyle = isDark ? "#FFFFFF" : `rgb(${hi})`;
        ctx.fill();
        ctx.strokeStyle = `rgba(${hi},0.9)`;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r + 2, 0, Math.PI * 2);
        ctx.stroke();
      } else {
        ctx.fillStyle = s.is_selected ? `rgba(${hi},0.92)` : `rgba(${rgb},0.65)`;
        ctx.fill();
      }
    }

    // Center glowing origin node
    ctx.beginPath();
    ctx.arc(xz, ys, 3.2, 0, Math.PI * 2);
    ctx.fillStyle = isDark ? "#FFFFFF" : "#1C2640";
    ctx.fill();

    // Leading sector diamond on axis
    if (topBullSector) {
      const ax = xOf(topBullSector.avg_chg_pct);
      ctx.save();
      ctx.fillStyle = `rgb(${bullHi})`;
      ctx.beginPath();
      ctx.moveTo(ax, ys - 3.5);
      ctx.lineTo(ax + 3.5, ys);
      ctx.lineTo(ax, ys + 3.5);
      ctx.lineTo(ax - 3.5, ys);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    setPulseHitDots(
      placed.map((p) => ({
        ticker: p.d.ticker,
        x: p.x,
        y: p.y,
        r: p.r,
        chg: p.d.chg_pct,
        sector: p.d.sector,
      })),
    );
  }, [dots, nBull, nBear, isDark, hoveredTicker, hoveredSector, topBullSector]);

  // Render Main Left-to-Right Plume & Selection Spine Gate Canvas
  useEffect(() => {
    const canvas = plumeCanvasRef.current;
    if (!canvas) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const W = 540;
    const H = 640;
    canvas.width = W * dpr;
    canvas.height = H * dpr;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);

    const bullCol = isDark ? "25,229,140" : "14,159,99";
    const bullHi = isDark ? "124,255,196" : "8,122,74";
    const bearCol = isDark ? "255,59,92" : "226,61,79";
    const bearHi = isDark ? "255,154,168" : "194,29,60";
    const inkMuted = isDark ? "rgba(154,168,189,0.65)" : "rgba(67,79,99,0.75)";
    const gridCol = isDark ? "rgba(255,255,255,0.045)" : "rgba(15,23,42,0.06)";

    const T0 = 16;
    const T1 = H - 18;
    const totalN = Math.max(1, sortedDots.length);
    const pitch = (T1 - T0) / totalN;
    const bullCount = sortedDots.filter((d) => d.side === "BULL").length;
    const yT = T0 + bullCount * pitch;

    const xTherm = 14;
    const xOrigin = 54;
    const xNow = 416;
    const xGate = 496;
    const xOut = 538;

    // 1. Thermometer Bar on Far Left + Y-Axis Ticks
    ctx.save();
    ctx.fillStyle = `rgba(${bullCol},0.65)`;
    ctx.fillRect(xTherm, T0, 5, Math.max(0, yT - T0));
    ctx.fillStyle = `rgba(${bearCol},0.65)`;
    ctx.fillRect(xTherm, yT, 5, Math.max(0, T1 - yT));
    ctx.fillStyle = isDark ? "#FFFFFF" : "#1C2640";
    ctx.fillRect(xTherm - 2, yT - 1.5, 9, 3);
    ctx.restore();

    // Rank-quantile + asinh horn Y mapper
    const posVals = sortedDots.filter((d) => d.chg_pct > 0).map((d) => d.chg_pct);
    const negVals = sortedDots.filter((d) => d.chg_pct <= 0).map((d) => d.chg_pct);
    const knots: [number, number][] = [[0, yT]];
    posVals.forEach((v, i) => knots.push([v, T0 + (i + 0.5) * ((yT - T0) / Math.max(1, posVals.length))]));
    negVals.forEach((v, i) => knots.push([v, yT + (i + 0.5) * ((T1 - yT) / Math.max(1, negVals.length))]));
    knots.sort((a, b) => b[0] - a[0]);

    const yOfPct = (v: number) => {
      if (Math.abs(v) < 1e-6) return yT;
      if (v >= knots[0][0]) return T0 + 4;
      if (v <= knots[knots.length - 1][0]) return T1 - 4;
      for (let i = 0; i < knots.length - 1; i++) {
        const [v0, y0] = knots[i];
        const [v1, y1] = knots[i + 1];
        if (v <= v0 && v >= v1) {
          const t = v0 === v1 ? 0 : (v - v0) / (v1 - v0);
          return y0 + (y1 - y0) * t;
        }
      }
      return yT;
    };

    const yLabels = [5, 3, 2, 1, 0.5, 0, -0.5, -1, -2, -3];
    ctx.font = "500 9px monospace";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    let lastDrawnY = -999;
    for (const v of yLabels) {
      const yy = yOfPct(v);
      if (Math.abs(yy - lastDrawnY) < 15 && v !== 0) continue;
      lastDrawnY = yy;
      ctx.fillStyle = v === 0 ? (isDark ? "#E8F1FF" : "#0F172A") : inkMuted;
      ctx.fillText(v === 0 ? "0" : v > 0 ? `+${v}` : String(v), xOrigin - 8, yy);
      ctx.fillStyle = gridCol;
      ctx.fillRect(xOrigin, Math.round(yy), xNow - xOrigin, 1);
    }

    // 2. Soft Liquidity Walls (Blue Horizontal Beams)
    for (const v of [2, 1, 0.5, -0.5, -1, -2]) {
      const yy = yOfPct(v);
      const wallGrad = ctx.createLinearGradient(xOrigin + 40, 0, xNow, 0);
      wallGrad.addColorStop(0, "rgba(47,107,255,0)");
      wallGrad.addColorStop(0.2, isDark ? "rgba(47,107,255,0.18)" : "rgba(37,99,235,0.12)");
      wallGrad.addColorStop(1, isDark ? "rgba(47,107,255,0.22)" : "rgba(37,99,235,0.15)");
      ctx.fillStyle = wallGrad;
      ctx.fillRect(xOrigin + 40, yy - 1.5, xNow - xOrigin - 40, 3);
    }

    // 3. Volumetric Bull/Bear Plume Under-Glow Lobes
    const bullLobe = ctx.createLinearGradient(xOrigin, yT, xNow, T0);
    bullLobe.addColorStop(0, `rgba(${bullCol},${isDark ? 0.16 : 0.11})`);
    bullLobe.addColorStop(1, `rgba(${bullCol},0.02)`);
    ctx.fillStyle = bullLobe;
    ctx.beginPath();
    ctx.moveTo(xOrigin, yT);
    ctx.bezierCurveTo(xOrigin + 90, yT - 10, xOrigin + 160, T0 + 20, xNow, T0);
    ctx.lineTo(xNow, yT);
    ctx.closePath();
    ctx.fill();

    const bearLobe = ctx.createLinearGradient(xOrigin, yT, xNow, T1);
    bearLobe.addColorStop(0, `rgba(${bearCol},${isDark ? 0.16 : 0.11})`);
    bearLobe.addColorStop(1, `rgba(${bearCol},0.02)`);
    ctx.fillStyle = bearLobe;
    ctx.beginPath();
    ctx.moveTo(xOrigin, yT);
    ctx.bezierCurveTo(xOrigin + 90, yT + 10, xOrigin + 160, T1 - 20, xNow, T1);
    ctx.lineTo(xNow, yT);
    ctx.closePath();
    ctx.fill();

    // 4. Individual Stock Plume Trajectories (0% -> NOW Lane)
    const hasBrush = Boolean(hoveredTicker || hoveredSector);
    sortedDots.forEach((d, idx) => {
      const laneY = T0 + (idx + 0.5) * pitch;
      const isLit = hoveredTicker === d.ticker || (hoveredSector && d.sector === hoveredSector);
      const isBull = d.side === "BULL";
      const rgb = isBull ? bullCol : bearCol;
      const hi = isBull ? bullHi : bearHi;

      const series = d.plume_series && d.plume_series.length >= 2 ? d.plume_series : [0, d.chg_pct * 0.3, d.chg_pct * 0.7, d.chg_pct];
      const nPts = series.length;

      ctx.save();
      if (isLit) {
        ctx.strokeStyle = isDark ? "#FFFFFF" : `rgb(${hi})`;
        ctx.lineWidth = 2.2;
        ctx.shadowColor = `rgba(${rgb},0.85)`;
        ctx.shadowBlur = 8;
      } else if (d.is_hero) {
        ctx.strokeStyle = `rgba(${hi},${hasBrush ? 0.25 : isDark ? 0.85 : 0.8})`;
        ctx.lineWidth = 1.65;
      } else if (d.is_selected) {
        ctx.strokeStyle = `rgba(${rgb},${hasBrush ? 0.12 : isDark ? 0.45 : 0.42})`;
        ctx.lineWidth = 1.0;
      } else {
        ctx.strokeStyle = `rgba(${rgb},${hasBrush ? 0.05 : isDark ? 0.16 : 0.14})`;
        ctx.lineWidth = 0.65;
      }

      ctx.beginPath();
      ctx.moveTo(xOrigin, yT);
      for (let i = 1; i < nPts; i++) {
        const u = i / (nPts - 1);
        const px = xOrigin + u * (xNow - xOrigin);
        // Smooth blend from % scale trajectory to sorted rank lane at NOW
        const pyScale = yOfPct(series[i]);
        const py = i === nPts - 1 ? laneY : pyScale * (1 - u * 0.35) + laneY * (u * 0.35);
        ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.restore();

      // 5. Stage B: Horizontal Funnel Bar from NOW Line -> Selection Gate
      const selBarLen = d.is_selected ? xGate - xNow : Math.max(12, Math.min(72, (Math.abs(d.chg_pct) / 5) * 76));
      const barH = Math.max(1.2, Math.min(3.2, pitch - 1.2));
      const barY = laneY - barH / 2;

      if (d.is_selected) {
        const bg = ctx.createLinearGradient(xNow, 0, xGate, 0);
        bg.addColorStop(0, `rgba(${rgb},0.22)`);
        bg.addColorStop(0.6, `rgba(${rgb},0.55)`);
        bg.addColorStop(1, `rgba(${hi},0.9)`);
        ctx.fillStyle = bg;
        ctx.fillRect(xNow + 2, barY, selBarLen - 4, barH);
        // Bright tip at Gate
        ctx.fillStyle = isLit ? "#FFFFFF" : `rgb(${hi})`;
        ctx.fillRect(xGate - 2, barY, 2.5, barH);
      } else {
        ctx.fillStyle = `rgba(${rgb},${isDark ? 0.25 : 0.22})`;
        ctx.fillRect(xNow + 2, barY, selBarLen, Math.max(1, barH * 0.8));
      }
    });

    // 6. Central Zero-Spine Line + NOW Vertical Glow + Selection Gate Brackets
    // Zero horizontal spine
    ctx.strokeStyle = isDark ? "rgba(232,241,255,0.65)" : "rgba(28,38,64,0.55)";
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(xOrigin, yT);
    ctx.lineTo(xGate, yT);
    ctx.stroke();

    // Vertical NOW line + glow
    const nowGlow = ctx.createLinearGradient(xNow - 18, 0, xNow + 18, 0);
    nowGlow.addColorStop(0, "rgba(169,184,255,0)");
    nowGlow.addColorStop(0.5, isDark ? "rgba(232,241,255,0.22)" : "rgba(28,38,64,0.12)");
    nowGlow.addColorStop(1, "rgba(169,184,255,0)");
    ctx.fillStyle = nowGlow;
    ctx.fillRect(xNow - 18, T0 - 6, 36, T1 - T0 + 12);

    ctx.fillStyle = isDark ? "rgba(232,241,255,0.75)" : "rgba(28,38,64,0.65)";
    ctx.fillRect(xNow, T0 - 6, 1.2, T1 - T0 + 12);

    // Gate Bracket: Top Bull Window & Bottom Bear Window
    const bullSelCount = sortedDots.filter((d) => d.side === "BULL" && d.is_selected).length;
    const bearSelCount = sortedDots.filter((d) => d.side === "BEAR" && d.is_selected).length;

    const drawGateWindow = (yA: number, yB: number, rgb: string, hi: string) => {
      if (yB <= yA) return;
      ctx.save();
      ctx.strokeStyle = `rgba(${rgb},0.42)`;
      ctx.lineWidth = 1;
      ctx.strokeRect(xNow + 2, yA - 2, xGate - xNow - 2, yB - yA + 4);
      // Glowing slit on Gate
      ctx.fillStyle = `rgb(${hi})`;
      ctx.shadowColor = `rgba(${rgb},0.9)`;
      ctx.shadowBlur = 8;
      ctx.fillRect(xGate - 1, yA, 2.5, yB - yA);
      ctx.restore();
    };

    if (bullSelCount > 0) {
      drawGateWindow(T0, T0 + bullSelCount * pitch, bullCol, bullHi);
      // Output bezier fan from Bull Gate to Top Half of Mosaic
      ctx.strokeStyle = `rgba(${bullCol},0.45)`;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(xGate, T0);
      ctx.bezierCurveTo(xGate + 20, T0, xOut - 20, T0, xOut, T0);
      ctx.moveTo(xGate, T0 + bullSelCount * pitch);
      ctx.bezierCurveTo(xGate + 20, T0 + bullSelCount * pitch, xOut - 20, H * 0.48, xOut, H * 0.48);
      ctx.stroke();
    }
    if (bearSelCount > 0) {
      drawGateWindow(T1 - bearSelCount * pitch, T1, bearCol, bearHi);
      // Output bezier fan from Bear Gate to Bottom Half of Mosaic
      ctx.strokeStyle = `rgba(${bearCol},0.45)`;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(xGate, T1 - bearSelCount * pitch);
      ctx.bezierCurveTo(xGate + 20, T1 - bearSelCount * pitch, xOut - 20, H * 0.52, xOut, H * 0.52);
      ctx.moveTo(xGate, T1);
      ctx.bezierCurveTo(xGate + 20, T1, xOut - 20, T1, xOut, T1);
      ctx.stroke();
    }

    // Center hatched dark lens wedge between Bull & Bear gates
    ctx.fillStyle = isDark ? "rgba(2,4,8,0.65)" : "rgba(226,232,240,0.45)";
    ctx.beginPath();
    ctx.moveTo(xGate, T0 + bullSelCount * pitch);
    ctx.bezierCurveTo(xGate + 20, T0 + bullSelCount * pitch, xOut - 20, H * 0.48, xOut, H * 0.48);
    ctx.lineTo(xOut, H * 0.52);
    ctx.bezierCurveTo(xOut - 20, H * 0.52, xGate + 20, T1 - bearSelCount * pitch, xGate, T1 - bearSelCount * pitch);
    ctx.closePath();
    ctx.fill();

    // Glowing Beacon at (xOrigin, yT) + Nodes + Total -> Selected Counts
    const drawNode = (cx: number, cy: number, rad: number) => {
      ctx.save();
      ctx.fillStyle = isDark ? "#FFFFFF" : "#1C2640";
      ctx.shadowColor = isDark ? "rgba(169,184,255,0.9)" : "rgba(28,38,64,0.4)";
      ctx.shadowBlur = 10;
      ctx.beginPath();
      ctx.arc(cx, cy, rad, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    };
    drawNode(xOrigin, yT, 3.5);
    drawNode(xNow, yT, 4);
    drawNode(xGate, yT, 4.5);

    // Station count pills (e.g. 104 -> 40)
    const drawCountPill = (txt: string, cx: number, cy: number) => {
      ctx.font = "700 10px monospace";
      const tw = ctx.measureText(txt).width + 8;
      ctx.fillStyle = isDark ? "rgba(4,6,10,0.88)" : "rgba(255,255,255,0.94)";
      ctx.strokeStyle = isDark ? "rgba(154,168,189,0.3)" : "rgba(28,38,64,0.22)";
      ctx.lineWidth = 1;
      ctx.fillRect(cx - tw / 2, cy - 8, tw, 15);
      ctx.strokeRect(cx - tw / 2, cy - 8, tw, 15);
      ctx.fillStyle = isDark ? "#E8F1FF" : "#0F172A";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(txt, cx, cy);
    };
    drawCountPill(String(totalScanned), xNow - 16, yT - 16);
    drawCountPill(String(selectedCount), xGate + 18, yT - 16);
  }, [sortedDots, totalScanned, selectedCount, isDark, hoveredTicker, hoveredSector]);

  const handlePulsePointerMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const cv = pulseCanvasRef.current;
    if (!cv || !pulseHitDots.length) return;
    const rect = cv.getBoundingClientRect();
    const scaleX = 440 / rect.width;
    const scaleY = 74 / rect.height;
    const mx = (e.clientX - rect.left) * scaleX;
    const my = (e.clientY - rect.top) * scaleY;
    let best: (typeof pulseHitDots)[0] | null = null;
    let minD = 11;
    for (const d of pulseHitDots) {
      const dist = Math.hypot(d.x - mx, d.y - my);
      if (dist < minD) {
        minD = dist;
        best = d;
      }
    }
    onHoverTicker(best ? best.ticker : null);
  };

  return (
    <div className="relative flex flex-col h-full w-full select-none overflow-hidden rounded-xl border border-slate-200 dark:border-[#1A2433] bg-slate-50/70 dark:bg-[#04060A]">
      {/* Top Crest: Market Pulse Swarm + Leading Sector + Bullish/Bearish Counts */}
      <div className="relative flex items-center justify-between gap-2 px-3 pt-2 pb-1 border-b border-slate-200/70 dark:border-[#1A2433]/80">
        <div className="relative flex-1 min-w-0">
          {topBullSector && (
            <button
              type="button"
              onClick={() => onSelectSector(activeSector === topBullSector.sector ? "ALL" : topBullSector.sector)}
              onMouseEnter={() => onHoverSector(topBullSector.sector)}
              onMouseLeave={() => onHoverSector(null)}
              className="inline-flex items-center gap-1 text-[10px] font-semibold tracking-wider uppercase text-emerald-700 dark:text-[#7CFFC4] hover:underline mb-0.5"
            >
              <span className="text-[9px] text-slate-400 dark:text-slate-500">LEAD</span>
              <span className="font-bold">{topBullSector.sector}</span>
              <span className="font-mono">
                {topBullSector.avg_chg_pct >= 0 ? "+" : ""}
                {topBullSector.avg_chg_pct.toFixed(2)}%
              </span>
            </button>
          )}
          <canvas
            ref={pulseCanvasRef}
            onMouseMove={handlePulsePointerMove}
            onMouseLeave={() => onHoverTicker(null)}
            onClick={() => {
              if (hoveredTicker) onSelectTicker(hoveredTicker);
            }}
            className="w-full h-[64px] block cursor-crosshair"
            title="Every dot is a scanned stock (% move from 0 axis). Hover to brush, click to inspect."
          />
        </div>

        {/* Right Side: Bullish / Bearish Breadth Counts */}
        <div className="flex flex-col items-end justify-center gap-1 shrink-0 pl-1">
          <div className="text-right leading-none">
            <div className="text-[8px] font-bold tracking-widest uppercase text-emerald-700 dark:text-[#19E58C]">
              ▲ BULLISH
            </div>
            <div className="text-[19px] font-mono font-bold tabular-nums text-emerald-600 dark:text-[#19E58C] leading-tight">
              {nBull}
            </div>
          </div>
          <div className="text-right leading-none">
            <div className="text-[8px] font-bold tracking-widest uppercase text-rose-700 dark:text-[#FF3B5C]">
              ▼ BEARISH
            </div>
            <div className="text-[19px] font-mono font-bold tabular-nums text-rose-600 dark:text-[#FF3B5C] leading-tight">
              {nBear}
            </div>
          </div>
        </div>
      </div>

      {/* Main Plume Stage + Left-Overlay Sector Breadth Chips */}
      <div className="relative flex-1 min-h-0">
        <canvas ref={plumeCanvasRef} className="w-full h-full block" />

        {/* Bullish Sector Breadth Chips (upper left inside plume) */}
        <div className="absolute left-[54px] top-2.5 flex flex-col gap-[3px] z-10 max-h-[46%] overflow-hidden pointer-events-auto">
          {bullSectors.map((sec) => {
            const isSel = activeSector.toLowerCase() === sec.sector.toLowerCase();
            const isHot = hoveredSector === sec.sector || isSel;
            const nDots = Math.min(8, Math.max(2, sec.total));
            const bullDots = Math.round((sec.bull / Math.max(1, sec.total)) * nDots);
            return (
              <button
                key={sec.sector}
                type="button"
                onClick={() => onSelectSector(isSel ? "ALL" : sec.sector)}
                onMouseEnter={() => onHoverSector(sec.sector)}
                onMouseLeave={() => onHoverSector(null)}
                className={`w-[126px] rounded-[4px] border px-1.5 py-[2.5px] text-left transition-all ${
                  isHot
                    ? "border-emerald-500 bg-white dark:bg-[#0A1318] shadow-md opacity-100 scale-[1.02]"
                    : "border-slate-300/80 dark:border-[#1A2433] bg-white/85 dark:bg-[#04060A]/82 opacity-80 hover:opacity-100"
                }`}
              >
                <div className="flex items-center justify-between gap-1 text-[8.5px] leading-none">
                  <span className="font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300 truncate">
                    {sec.sector}
                  </span>
                  <span className="font-mono font-semibold text-emerald-700 dark:text-[#3FD698] tabular-nums shrink-0">
                    +{sec.avg_chg_pct.toFixed(2)}%
                  </span>
                </div>
                <div className="mt-[2px] flex gap-[1.5px] h-[4px]">
                  {Array.from({ length: nDots }, (_, i) => (
                    <span
                      key={i}
                      className={`flex-1 rounded-[1px] ${
                        i < bullDots
                          ? "bg-emerald-500/85 dark:bg-[#1E9E6E]"
                          : "bg-rose-500/65 dark:bg-[#C23A52]/80"
                      }`}
                    />
                  ))}
                </div>
              </button>
            );
          })}
        </div>

        {/* Bearish Sector Breadth Chips (lower left inside plume) */}
        <div className="absolute left-[54px] bottom-2.5 flex flex-col gap-[3px] z-10 max-h-[38%] overflow-hidden pointer-events-auto">
          {bearSectors.map((sec) => {
            const isSel = activeSector.toLowerCase() === sec.sector.toLowerCase();
            const isHot = hoveredSector === sec.sector || isSel;
            const nDots = Math.min(8, Math.max(2, sec.total));
            const bullDots = Math.round((sec.bull / Math.max(1, sec.total)) * nDots);
            return (
              <button
                key={sec.sector}
                type="button"
                onClick={() => onSelectSector(isSel ? "ALL" : sec.sector)}
                onMouseEnter={() => onHoverSector(sec.sector)}
                onMouseLeave={() => onHoverSector(null)}
                className={`w-[126px] rounded-[4px] border px-1.5 py-[2.5px] text-left transition-all ${
                  isHot
                    ? "border-rose-500 bg-white dark:bg-[#14080C] shadow-md opacity-100 scale-[1.02]"
                    : "border-slate-300/80 dark:border-[#1A2433] bg-white/85 dark:bg-[#04060A]/82 opacity-80 hover:opacity-100"
                }`}
              >
                <div className="flex items-center justify-between gap-1 text-[8.5px] leading-none">
                  <span className="font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300 truncate">
                    {sec.sector}
                  </span>
                  <span className="font-mono font-semibold text-rose-700 dark:text-[#EC6880] tabular-nums shrink-0">
                    {sec.avg_chg_pct >= 0 ? "+" : ""}
                    {sec.avg_chg_pct.toFixed(2)}%
                  </span>
                </div>
                <div className="mt-[2px] flex gap-[1.5px] h-[4px]">
                  {Array.from({ length: nDots }, (_, i) => (
                    <span
                      key={i}
                      className={`flex-1 rounded-[1px] ${
                        i < bullDots
                          ? "bg-emerald-500/85 dark:bg-[#1E9E6E]"
                          : "bg-rose-500/75 dark:bg-[#C23A52]/85"
                      }`}
                    />
                  ))}
                </div>
              </button>
            );
          })}
        </div>

        {/* Bottom Axis Indicator */}
        {topBearSector && (
          <div className="pointer-events-none absolute right-3 bottom-1.5 text-[9px] font-mono text-slate-400 dark:text-slate-500">
            LAG {topBearSector.sector} {topBearSector.avg_chg_pct.toFixed(2)}%
          </div>
        )}
      </div>
    </div>
  );
}
