import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { api } from "./api/client";
import type { components } from "./api/schema";
import { RunStepsPanel, useNow, useRunProgress } from "./RunAnalysisModal";
import { Reasons } from "./RecommendationPanel";
import { DRIFT_TONE, FallbackMarker, LABEL_TONE, Pill, RULE_TONE, TrajectoryLink } from "./ui";

type Schemas = components["schemas"];
type DriftCard = Schemas["DriftCard"];
type RiskCard = Schemas["RiskCard"];
type SuitabilityCard = Schemas["SuitabilityCard"];
type TiltCard = Schemas["TiltCard"];
type TradeLinesCard = Schemas["TradeLinesCard"];
type MemoCard = Schemas["MemoCard"];
type RunCard = Schemas["RunCard"];
type ClassDrift = Schemas["ClassDriftOut"];
type Rules = Schemas["SuitabilityOut"]["rules"];

const money = (n: number) => n.toLocaleString(undefined, { maximumFractionDigits: 0 });

function CardShell({
  title,
  subtitle,
  link,
  linkText,
  children,
}: {
  title: string;
  subtitle: string;
  link: string;
  linkText: string;
  children: ReactNode;
}) {
  return (
    <section className="rounded-lg border border-line p-3" aria-label={title}>
      <h3 className="font-semibold text-ink">{title}</h3>
      <p className="text-ink-3">{subtitle}</p>
      <div className="mt-2 space-y-1">{children}</div>
      <Link className="btn btn-sm mt-3" to={link}>
        {linkText}
      </Link>
    </section>
  );
}

function DriftTable({ rows, heading }: { rows: ClassDrift[]; heading: string }) {
  const tilted = rows.some((r) => r.tilted_target_pct != null);
  return (
    <table className="w-full text-left">
      <thead>
        <tr className="text-ink-3">
          <th>{heading}</th>
          <th>Actual %</th>
          <th>Target %</th>
          <th>Drift pp</th>
          {tilted && <th>Tilted Target %</th>}
          {tilted && <th>Drift vs Tilted pp</th>}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.asset_class}>
            <td>{r.asset_class}</td>
            <td className="mono">{r.actual_pct.toFixed(2)}</td>
            <td className="mono">{r.target_pct.toFixed(2)}</td>
            <td>
              <Pill tone={DRIFT_TONE[r.status]}>{r.signed_pp.toFixed(2)}</Pill>
            </td>
            {tilted && <td className="mono">{r.tilted_target_pct?.toFixed(2)}</td>}
            {tilted && <td className="mono">{r.tilted_signed_pp?.toFixed(2)}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function DriftCardView({ card }: { card: DriftCard }) {
  return (
    <CardShell
      title="Explain drift"
      subtitle={`${card.client_id} · Analysis Run ${card.run_id} · as of ${card.as_of}`}
      link={card.link}
      linkText="Open Portfolio"
    >
      <p>
        Portfolio Drift <span className="mono font-semibold">{card.portfolio_drift_pp.toFixed(2)} pp</span> · Tolerance
        Band warn {card.tolerance_band.warn} pp, breach {card.tolerance_band.breach} pp
      </p>
      <DriftTable rows={card.asset_classes} heading="Asset class" />
    </CardShell>
  );
}

export function RiskCardView({ card }: { card: RiskCard }) {
  return (
    <CardShell
      title="Check risk"
      subtitle={`${card.client_id} · ${card.risk_profile} · Analysis Run ${card.run_id}`}
      link={card.link}
      linkText="Open Portfolio"
    >
      <p>
        Priority score <span className="mono font-semibold">{card.score.toFixed(1)}</span>{" "}
        <Pill tone={LABEL_TONE[card.label as keyof typeof LABEL_TONE] ?? "mute"}>{card.label}</Pill>
      </p>
      <p>
        Risk component: raw <span className="mono">{card.risk.raw.toFixed(2)}</span> × weight{" "}
        <span className="mono">{card.risk.weight}</span> ={" "}
        <span className="mono font-semibold">{card.risk.points.toFixed(2)} points</span>
      </p>
    </CardShell>
  );
}

function RuleList({ rules }: { rules: Rules }) {
  return (
    <ul className="space-y-1">
      {rules.map((r) => (
        <li key={r.rule_id}>
          <Pill tone={RULE_TONE[r.status]}>{r.status}</Pill> <span className="mono text-ink-3">{r.rule_id}</span>{" "}
          {r.name}
          {r.findings.length > 0 && (
            <ul className="ml-4 text-ink-3">
              {r.findings.map((f) => (
                <li key={f.subject}>
                  {f.subject}: <span className="mono">{f.actual}</span> against limit{" "}
                  <span className="mono">{f.limit}</span>
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}

export function SuitabilityCardView({ card }: { card: SuitabilityCard }) {
  return (
    <CardShell
      title="Check suitability"
      subtitle={`${card.client_id} · Analysis Run ${card.run_id}`}
      link={card.link}
      linkText="Open Portfolio"
    >
      <h4 className="font-semibold text-ink">
        Portfolio <Pill tone={RULE_TONE[card.portfolio.status]}>{card.portfolio.status}</Pill>
      </h4>
      <RuleList rules={card.portfolio.rules} />
      {card.post_trade ? (
        <>
          <h4 className="mt-2 font-semibold text-ink">
            After the Recommendation <Pill tone={RULE_TONE[card.post_trade.status]}>{card.post_trade.status}</Pill>
          </h4>
          <RuleList rules={card.post_trade.rules} />
        </>
      ) : (
        <p className="text-ink-3">No current Recommendation, so nothing to check post-trade.</p>
      )}
    </CardShell>
  );
}

export function TiltCardView({ card }: { card: TiltCard }) {
  const { tilt } = card;
  return (
    <CardShell
      title="Research Tilt"
      subtitle={`${card.client_id} · Recommendation ${card.recommendation_id} v${card.version} · bound ±${tilt.bound_pp} pp`}
      link={card.link}
      linkText="Open Portfolio"
    >
      <p className="flex flex-wrap items-center gap-2">
        <FallbackMarker source={card.source} />
        <TrajectoryLink trajectoryId={card.trajectory_id} />
      </p>
      {tilt.status === "failed" && (
        <p className="callout callout-warn">The tilt failed, so the plain Recommendation stands.</p>
      )}
      <ul className="space-y-2">
        {tilt.entries.map((e) => (
          <li key={`${e.subject_kind}:${e.subject}`}>
            <span className="font-semibold">{e.subject}</span> <span className="text-ink-3">({e.subject_kind})</span>:
            sized <span className="mono">{e.sized_pp}</span> pp, allowed <span className="mono">{e.allowed_pp}</span> pp{" "}
            {e.clipped && <Pill tone="warn">clipped</Pill>}
            <p className="text-ink-3">{e.reason}</p>
            {e.choices.length > 0 && (
              <ul className="ml-4 space-y-1" aria-label={`Choices on ${e.subject}`}>
                {e.choices.map((ch) => (
                  <li key={ch.insight_id} className="flex flex-wrap items-center gap-1">
                    <span className="mono text-ink-3">
                      Insight #{ch.insight_id} · {ch.direction} · {ch.confidence}
                    </span>
                    <Pill tone={ch.size === "skip" ? "mute" : "info"}>{ch.size}</Pill>
                    <span className="mono">{ch.pp} pp</span>
                    {ch.claim && (
                      <Pill tone={ch.claim.grounded ? "pos" : "warn"} title={ch.claim.issues.join("; ")}>
                        {ch.claim.grounded ? "grounded" : "flagged"}
                      </Pill>
                    )}
                    <span className="text-ink-2">{ch.claim?.text ?? ch.reason}</span>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
      {card.insights.length > 0 && (
        <ul className="space-y-1" aria-label="Approved Insights">
          {card.insights.map((i) => (
            <li key={i.id} className="border-l-2 border-line pl-2 text-ink-2">
              <span className="mono text-ink-3">
                {i.subject} · {i.direction} · {i.report_id} p{i.page}
              </span>
              <blockquote>{i.passage}</blockquote>
            </li>
          ))}
        </ul>
      )}
    </CardShell>
  );
}

export function TradeLinesCardView({ card }: { card: TradeLinesCard }) {
  return (
    <CardShell
      title="Trade Lines"
      subtitle={`${card.client_id} · Recommendation ${card.recommendation_id} v${card.version} · ${card.status} · turnover ${card.turnover_pct.toFixed(2)}% of ${money(card.total_value)}`}
      link={card.link}
      linkText="Open Portfolio"
    >
      <p className="flex flex-wrap items-center gap-2">
        <FallbackMarker source={card.source} />
        <TrajectoryLink trajectoryId={card.trajectory_id} />
      </p>
      <table className="w-full text-left">
        <thead>
          <tr className="text-ink-3">
            <th>Side</th>
            <th>Instrument</th>
            <th>Account</th>
            <th>Qty</th>
            <th>Amount</th>
            <th>% of Portfolio</th>
            <th>Gain (short / long)</th>
            <th>Est. cost</th>
            <th>Why</th>
          </tr>
        </thead>
        <tbody>
          {card.trade_lines.map((l, n) => (
            <tr key={n}>
              <td>
                <Pill tone={l.side === "buy" ? "pos" : "neg"}>{l.side}</Pill>
              </td>
              <td>{l.symbol}</td>
              <td className="mono">{l.account_id}</td>
              <td className="mono">{l.quantity}</td>
              <td className="mono">{money(l.amount)}</td>
              <td className="mono">{l.pct_of_portfolio.toFixed(2)}</td>
              <td className="mono">
                {l.side === "sell" ? `${money(l.realised_short_gain)} / ${money(l.realised_long_gain)}` : "–"}
              </td>
              <td className="mono">{money(l.cost)}</td>
              <td>
                <Reasons reasons={l.reasons} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-ink-2">
        Realised gain on the sells: short-term <span className="mono">{money(card.realised_short_gain)}</span> ·
        long-term <span className="mono">{money(card.realised_long_gain)}</span> · estimated cost{" "}
        <span className="mono">{money(card.total_cost)}</span>
      </p>
      <DriftTable rows={card.post_trade_drift} heading="Post-trade asset class" />
    </CardShell>
  );
}

/** Write advisor memo: the memo just written, the newest of the Recommendation's memos. */
export function MemoCardView({ card }: { card: MemoCard }) {
  return (
    <CardShell
      title="Advisor memo"
      subtitle={`${card.client_id} · Recommendation ${card.recommendation_id} v${card.version} · ${card.claims_grounded} of ${card.claims_total} cited claims grounded`}
      link={card.link}
      linkText="Open Portfolio"
    >
      <p className="whitespace-pre-line text-ink-2">{card.memo}</p>
    </CardShell>
  );
}

/** Run Analysis, as the finished turn shows it: the run's outcome and each Run Step as it ended. */
export function RunCardView({ card }: { card: RunCard }) {
  const now = useNow(false); // a saved run is finished: no timer ticks
  return (
    <CardShell
      title="Analysis Run"
      subtitle={`Run #${card.run_id}${card.portfolios != null ? ` · ${card.portfolios} Portfolio{card.portfolios === 1 ? "" : "s"} scored` : ""}`}
      link={card.link}
      linkText="Open Queue"
    >
      <div className="space-y-2">
        <RunStepsPanel snap={card} now={now} />
      </div>
    </CardShell>
  );
}

/** The run the running turn waits on, live: the same progress stream the Run Analysis modal followed, attached by run id.
 * When the turn ends it is replaced by the run's saved card. */
export function LiveRunCard({ runId }: { runId: number }) {
  const first = useQuery({
    queryKey: ["analysis-run", runId],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/analysis/runs/{run_id}", { params: { path: { run_id: runId } } });
      if (error || !data) throw new Error("Could not load the run's progress");
      return data;
    },
    staleTime: Infinity,
    retry: 2,
  });
  const progress = useRunProgress(first.data ?? null);
  const now = useNow(progress != null && progress.snap.outcome == null);
  return (
    <section className="rounded-lg border border-line p-3" aria-label="Analysis Run progress">
      <h3 className="font-semibold text-ink">
        Analysis Run <span className="mono text-ink-3">#{runId}</span>
      </h3>
      <div className="mt-2 space-y-2">
        {progress ? (
          <RunStepsPanel snap={progress.snap} now={now} stream={progress.stream} pollFailed={progress.pollFailed} />
        ) : first.isError ? (
          <p className="text-neg">{first.error.message}</p>
        ) : (
          <p className="text-ink-3">Starting…</p>
        )}
      </div>
    </section>
  );
}
