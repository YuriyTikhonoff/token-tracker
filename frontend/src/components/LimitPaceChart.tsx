import { useId } from "react";

import type { UsageSnapshotTrend } from "../api/types";
import {
  SEVERITY_COLORS,
  ageLabel,
  formatSignedDuration,
  fmtWeekday,
  fmtWeekdayTime,
  limitWindowHours,
  localTime,
  projectionLines,
} from "../lib/format";
import { OVER_PACE_COLOR, UNDER_PACE_COLOR } from "./LimitRow";

interface LimitPaceChartProps {
  snapshot: UsageSnapshotTrend;
  /** Whose limit this is, when every account's weekly limit gets its own chart. */
  account?: { label: string; color: string };
}

const HOUR_MS = 3_600_000;
const WIDTH = 600;
const HEIGHT = 210;
const PAD = { left: 38, right: 14, top: 16, bottom: 26 };

const ACTUAL_COLOR = "#5b8def";
const PLAN_COLOR = "#8a8f98";
const GRID_COLOR = "#1d2129";
const AXIS_TEXT_COLOR = "#5c6068";

const Y_TICKS = [0, 25, 50, 75, 100];

// A reading older than this is not "now": the actual line stops at it, and what
// comes after is drawn as an estimate. /usage is read every few minutes while
// Claude Code runs, so an hour without one means the machine or the CLI was idle.
const OLD_READING_MS = HOUR_MS;

type Point = [ms: number, pct: number];

function linePath(points: Point[], x: (ms: number) => number, y: (pct: number) => number): string {
  return points
    .map(([ms, pct], index) => `${index ? "L" : "M"}${x(ms).toFixed(1)} ${y(pct).toFixed(1)}`)
    .join("");
}

// Usage over the current limit window against an even plan (the same linear
// pace LimitRow's bar uses): grey between the lines is unused plan, yellow is
// usage over it, and the dotted line carries the current rate on to the limit
// or the reset. When the last reading is old, the actual line and the gap stop
// at that reading (facts only); the time since is hatched as "no data", and the
// value now is marked as an estimate, since the rate of a busy afternoon says
// little about a quiet night. A window that has closed (the account was not
// read before its reset) is still drawn, up to the reset, from the readings it
// got: no estimate and no forecast, since that window is over.
export function LimitPaceChart({ snapshot, account }: LimitPaceChartProps) {
  const clipId = useId();
  if (!snapshot.resets_at) return null;
  // The server's flag is as of the last fetch; a page that could not reach it for
  // a while sees the reset pass on its own clock.
  const closed = snapshot.stale || new Date(snapshot.resets_at).getTime() <= Date.now();

  const windowHours = limitWindowHours(snapshot.scope);
  const end = new Date(snapshot.resets_at).getTime();
  const start = end - windowHours * HOUR_MS;
  const now = Math.min(Math.max(Date.now(), start), end);

  const x = (ms: number) => PAD.left + ((ms - start) / (end - start)) * (WIDTH - PAD.left - PAD.right);
  const y = (pct: number) => PAD.top + (1 - pct / 100) * (HEIGHT - PAD.top - PAD.bottom);
  const planAt = (ms: number) => ((ms - start) / (end - start)) * 100;

  const readMs = Math.min(Math.max(new Date(snapshot.captured_at).getTime(), start), now);
  const old = closed || now - readMs > OLD_READING_MS;
  // The point the facts reach: now while the reading is fresh, else the last reading.
  const factMs = old ? readMs : now;
  const factPct = Math.min(100, old ? snapshot.captured_pct_used : snapshot.pct_used);
  const pctNow = Math.min(100, snapshot.pct_used);

  const actual: Point[] = [
    [start, 0],
    ...snapshot.history
      .map((point): Point => [new Date(point.captured_at).getTime(), point.pct_used])
      .filter(([ms]) => ms > start && ms < factMs),
    [factMs, factPct],
  ];
  const planNow = planAt(now);
  const planFact = planAt(factMs);
  // The gap to the plan in time, the way the limit rows show their margin:
  // plus (green) is spare time under the plan, minus (yellow) is time over it.
  const gapHours = ((planFact - factPct) / 100) * windowHours;
  const actualPath = linePath(actual, x, y);
  const gapPath = `${actualPath}L${x(factMs)} ${y(planFact)}L${x(start)} ${y(0)}Z`;

  const projection = projectionLines(snapshot);
  const projectionColor = projection.severity ? SEVERITY_COLORS[projection.severity] : PLAN_COLOR;
  const rate = snapshot.rate_per_hour;
  const hitMs = rate > 0 ? factMs + ((100 - factPct) / rate) * HOUR_MS : null;
  const projectionEnd = hitMs !== null ? Math.min(hitMs, end) : end;
  const projectionEndPct = Math.min(100, factPct + (rate * (projectionEnd - factMs)) / HOUR_MS);
  const exhaustsBeforeReset = hitMs !== null && hitMs < end;

  const isWeekly = windowHours > 24;
  const tickStepMs = (isWeekly ? 24 : 1) * HOUR_MS;
  const xTicks: number[] = [];
  for (let ms = start; ms <= end + 1; ms += tickStepMs) xTicks.push(ms);
  const tickLabel = (ms: number, index: number) =>
    isWeekly ? (index === 0 ? fmtWeekdayTime(new Date(ms)) : fmtWeekday(new Date(ms))) : localTime(new Date(ms));

  const nowLabelOnLeft = (x(factMs) > WIDTH - 120 || old) && x(factMs) > PAD.left + 130;
  const gapColor = gapHours >= 0 ? SEVERITY_COLORS.ok : OVER_PACE_COLOR;
  const gapX = x(factMs) + (nowLabelOnLeft ? -8 : 8);
  // Between the lines when the facts reach now; at an old reading that spot is
  // crossed by the actual line, so the label goes under it (or above, over plan).
  const gapY = old
    ? gapHours >= 0 || y(factPct) - 22 < PAD.top + 10
      ? Math.min(y(0) - 18, y(factPct) + 18)
      : y(factPct) - 22
    : Math.max(PAD.top + 10, (y(factPct) + y(planFact)) / 2 + 2);
  const timeOf = (ms: number) => (isWeekly || closed ? fmtWeekdayTime(new Date(ms)) : localTime(new Date(ms)));
  const readTime = timeOf(readMs);
  const noDataHours = (now - readMs) / HOUR_MS;
  // The gap label sits under the last reading, so the estimate goes above its marker
  // unless that runs into the exhaust label along the 100% line.
  const estimateY = y(pctNow) - 9 > PAD.top + 22 ? y(pctNow) - 9 : y(pctNow) + 15;
  const hatchId = `${clipId}-hatch`;

  return (
    <section className="rounded-lg border border-[#262b36] bg-[#161a23] px-6 py-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-4 text-[0.85rem]">
        <span className="flex items-center gap-2 text-[#c7cbd4]">
          {account && (
            <>
              <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: account.color }} aria-hidden />
              <span>{account.label} ·</span>
            </>
          )}
          {snapshot.scope}: fact vs plan
        </span>
        <span className="text-[#5c6068]">plan: even pace to the reset</span>
      </div>
      {old && (
        // The same badge for every chart fed by the same reading: the tag is about the data
        // (stale), and a window that has ended since only adds a grey note at the end.
        <div className="mb-2 inline-flex max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-[#2f3442] bg-[#1b2029] py-[3px] pr-2.5 pl-[3px] text-[0.75rem] text-[#c7cbd4]">
          <span className="rounded bg-[#3a2c12] px-1.5 py-px text-[0.68rem] font-semibold tracking-wide text-[#e8bb5f]">
            STALE
          </span>
          <span>
            last reading {readTime}, {snapshot.captured_pct_used.toFixed(0)}%
          </span>
          <span className="text-[#5c6068]">·</span>
          <span className="text-[#8a8f98]">{ageLabel(snapshot.captured_at)}</span>
          {closed && (
            <>
              <span className="text-[#5c6068]">·</span>
              <span className="text-[#8a8f98]">window ended {timeOf(end)}</span>
            </>
          )}
        </div>
      )}
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="block h-auto w-full"
        role="img"
        aria-label={`${account ? `${account.label}, ` : ""}${snapshot.scope}: ${Math.round(factPct)}% used${old ? ` at ${readTime}` : ""}, plan ${Math.round(planFact)}%`}
      >
        <defs>
          <clipPath id={`${clipId}-over`}>
            <polygon points={`${x(start)},${y(0)} ${x(end)},${y(100)} ${x(start)},${y(100)}`} />
          </clipPath>
          <clipPath id={`${clipId}-under`}>
            <polygon points={`${x(start)},${y(0)} ${x(end)},${y(100)} ${x(end)},${y(0)}`} />
          </clipPath>
          <pattern id={hatchId} width={7} height={7} patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width={7} height={7} fill="#ffffff" fillOpacity={0.025} />
            <line x1={0} y1={0} x2={0} y2={7} stroke="#ffffff" strokeOpacity={0.08} strokeWidth={3} />
          </pattern>
        </defs>

        {Y_TICKS.map((pct) => (
          <g key={pct}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(pct)} y2={y(pct)} stroke={GRID_COLOR} />
            <text x={PAD.left - 6} y={y(pct) + 3.5} textAnchor="end" fontSize={10} fill={AXIS_TEXT_COLOR}>
              {pct}%
            </text>
          </g>
        ))}
        {xTicks.map((ms, index) => (
          <g key={ms}>
            <line x1={x(ms)} x2={x(ms)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke={GRID_COLOR} strokeDasharray="2 3" />
            <text
              x={x(ms)}
              y={HEIGHT - PAD.bottom + 15}
              textAnchor={index === 0 ? "start" : ms >= end ? "end" : "middle"}
              fontSize={10}
              fill={AXIS_TEXT_COLOR}
            >
              {tickLabel(ms, index)}
            </text>
          </g>
        ))}
        <line
          x1={PAD.left}
          x2={WIDTH - PAD.right}
          y1={y(100)}
          y2={y(100)}
          stroke={SEVERITY_COLORS.danger}
          strokeOpacity={0.55}
          strokeDasharray="5 4"
        />

        {old && noDataHours > 0.05 && (
          <g>
            <rect
              x={x(readMs)}
              y={y(100)}
              width={x(now) - x(readMs)}
              height={y(0) - y(100)}
              fill={`url(#${hatchId})`}
            />
            {x(now) - x(readMs) > 70 && (
              <text x={(x(readMs) + x(now)) / 2} y={y(0) - 8} textAnchor="middle" fontSize={10} fill={AXIS_TEXT_COLOR}>
                no data {noDataHours.toFixed(1)}h
              </text>
            )}
          </g>
        )}
        <path d={gapPath} fill={OVER_PACE_COLOR} fillOpacity={0.22} clipPath={`url(#${clipId}-over)`} />
        <path d={gapPath} fill={UNDER_PACE_COLOR} fillOpacity={0.9} clipPath={`url(#${clipId}-under)`} />
        <line
          x1={x(start)}
          y1={y(0)}
          x2={x(end)}
          y2={y(100)}
          stroke={PLAN_COLOR}
          strokeWidth={1.5}
          strokeDasharray="6 4"
        />

        {!closed && rate > 0 && (
          <line
            x1={x(factMs)}
            y1={y(factPct)}
            x2={x(projectionEnd)}
            y2={y(projectionEndPct)}
            stroke={projectionColor}
            strokeWidth={1.8}
            strokeDasharray="1.5 4"
            strokeLinecap="round"
          />
        )}
        {!closed && exhaustsBeforeReset && hitMs !== null && (
          <g>
            <circle cx={x(hitMs)} cy={y(100)} r={4} fill={projectionColor} />
            <text x={x(hitMs) - 6} y={y(100) - 6} textAnchor="end" fontSize={10.5} fill={projectionColor}>
              exhaust {timeOf(hitMs)}
            </text>
          </g>
        )}

        <path d={actualPath} fill="none" stroke={ACTUAL_COLOR} strokeWidth={2.2} strokeLinejoin="round" />
        {!closed && (
          <>
            <line x1={x(now)} x2={x(now)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke="#e6e6e6" strokeOpacity={0.35} />
            <circle cx={x(now)} cy={y(planNow)} r={3.4} fill="#161a23" stroke={PLAN_COLOR} strokeWidth={2} />
          </>
        )}
        <circle cx={x(factMs)} cy={y(factPct)} r={4.2} fill={ACTUAL_COLOR} stroke="#161a23" strokeWidth={2} />
        {old && !closed && (
          <g>
            <circle cx={x(now)} cy={y(pctNow)} r={4} fill="#161a23" stroke={projectionColor} strokeWidth={2} />
            <text
              x={x(now) - 8}
              y={estimateY}
              textAnchor="end"
              stroke="#161a23"
              strokeWidth={3}
              paintOrder="stroke"
              fontSize={10.5}
              fill={projectionColor}
            >
              ≈ {Math.round(pctNow)}% (estimate)
            </text>
          </g>
        )}
        <text
          x={gapX}
          y={gapY}
          textAnchor={nowLabelOnLeft ? "end" : "start"}
          stroke="#161a23"
          strokeWidth={3}
          paintOrder="stroke"
          fontSize={13}
          fontWeight={700}
          fill={gapColor}
        >
          {formatSignedDuration(gapHours)}
        </text>
        <text
          x={gapX}
          y={gapY + 13}
          textAnchor={nowLabelOnLeft ? "end" : "start"}
          stroke="#161a23"
          strokeWidth={3}
          paintOrder="stroke"
          fontSize={10}
          fill={AXIS_TEXT_COLOR}
        >
          {gapHours >= 0 ? "under plan" : "over plan"}
          {old ? `, ${readTime}` : ""}
        </text>
      </svg>
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-[0.72rem] text-[#5c6068]">
        <LegendLine color={ACTUAL_COLOR} label="actual" />
        <LegendLine color={PLAN_COLOR} label="plan" dash="dashed" />
        {!closed && (
          <LegendLine color={projectionColor} label={old ? "estimate at last rate" : "at current rate"} dash="dotted" />
        )}
        <LegendSwatch color={UNDER_PACE_COLOR} label="unused plan" />
        <LegendSwatch color={OVER_PACE_COLOR} label="over plan" />
        {old && noDataHours > 0.05 && <LegendSwatch color="repeating-linear-gradient(45deg,#ffffff26 0 2px,#ffffff08 2px 5px)" label="no data" />}
      </div>
    </section>
  );
}

function LegendLine({ color, label, dash = "solid" }: { color: string; label: string; dash?: "solid" | "dashed" | "dotted" }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <i className="inline-block w-4 border-t-2" style={{ borderColor: color, borderTopStyle: dash }} />
      {label}
    </span>
  );
}

function LegendSwatch({ color, label }: { color: string; label: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <i className="inline-block h-2.5 w-2.5 rounded-[2px]" style={{ background: color }} />
      {label}
    </span>
  );
}
