import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment } from "react";
import { api } from "./api/client";
import type { components } from "./api/schema";
import { usePublishScreen } from "./copilotScreen";
import { Empty, ErrorLine, Icon, PageHeader, Panel, Pill, ScoreDial } from "./ui";

const pct = (v: number | null) => (v === null ? "n/a" : `${(v * 100).toFixed(1)}%`);

function Kpi({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "pos" | "neg" }) {
  return (
    <div className="px-3 py-2">
      <p className="eyebrow">{label}</p>
      <p
        className={`mono text-[1.5385rem] font-semibold leading-tight ${tone === "neg" ? "text-neg" : tone === "pos" ? "text-pos" : ""}`}
      >
        {value}
      </p>
      {sub && <p className="text-ink-3">{sub}</p>}
    </div>
  );
}

const GOVERNANCE_SCREEN = { kind: "governance", entity_ids: {}, selected_item: null } as const;

const LOT_METHODS = [
  { value: "hifo", label: "HIFO: highest cost first" },
  { value: "fifo", label: "FIFO: oldest first" },
  { value: "long_term_first", label: "Long-term first" },
] as const;

type ComponentsConfigUpdate = components["schemas"]["ConfigUpdate"];

/** The config and a number field that saves its setting when it loses focus; a blank `optional` field sends null. */
function useConfigEditor(canEdit: boolean) {
  const qc = useQueryClient();
  const cfg = useQuery({
    queryKey: ["config"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/config");
      if (error || !data) throw new Error("Could not load settings");
      return data;
    },
  });
  const save = useMutation({
    mutationFn: async (body: ComponentsConfigUpdate) => {
      const { data, error } = await api.PATCH("/api/config", { body });
      if (error || !data) throw new Error("Could not save the setting");
      return data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["config"] }),
  });
  const field = (
    id: string,
    label: string,
    value: number | null | undefined,
    body: (v: number | null) => ComponentsConfigUpdate,
    optional = false,
  ) => (
    <Fragment key={id}>
      <label htmlFor={id} className="text-ink-3">
        {label}
      </label>
      <input
        id={id}
        key={`${id}-${value}`}
        type="number"
        step="any"
        min="0"
        className="field max-w-[8rem]"
        defaultValue={value ?? ""}
        placeholder={optional ? "no limit" : undefined}
        disabled={!canEdit || !cfg.data || save.isPending}
        onBlur={(e) => {
          const v = e.target.value === "" ? null : Number(e.target.value);
          if (v !== (value ?? null) && (v !== null || optional)) save.mutate(body(v));
        }}
      />
    </Fragment>
  );
  return { cfg, save, field };
}

/** Research Tilt sizing: pp at a full tilt by Insight confidence, the bound per Risk Profile, and the total cap multiple. */
function TiltSettings({ canEdit }: { canEdit: boolean }) {
  const { cfg, save, field } = useConfigEditor(canEdit);
  const c = cfg.data;
  return (
    <Panel title="Research Tilt sizing" label="Research Tilt sizing">
      {cfg.isError ? (
        <ErrorLine>{cfg.error.message}</ErrorLine>
      ) : (
        <div className="grid grid-cols-[11rem_1fr] items-center gap-y-1">
          {(["low", "medium", "high"] as const).map((k) =>
            field(`tilt-confidence-${k}`, `Full tilt, ${k} confidence (pp)`, c?.tilt_confidence_pp[k], (v) => ({
              tilt_confidence_pp: { [k]: v ?? 0 },
            })),
          )}
          {(["conservative", "moderate", "growth", "aggressive"] as const).map((k) =>
            field(`tilt-bound-${k}`, `Bound, ${k} (pp)`, c?.tilt_bound_pp[k], (v) => ({
              tilt_bound_pp: { [k]: v ?? 0 },
            })),
          )}
          {field("tilt-cap", "Total cap (× bound)", c?.tilt_total_cap_multiple, (v) => ({
            tilt_total_cap_multiple: v ?? undefined,
          }))}
          {field("tilt-trigger", "Tilt trigger inside bands (pp)", c?.tilt_trigger_pp, (v) => ({
            tilt_trigger_pp: v ?? undefined,
          }))}
          <p className="col-span-2 text-ink-3">
            The AI chooses skip, half or full per Insight; the engine sizes it from these figures. Applies from the next
            Analysis Run and is recorded in its config.
          </p>
          {save.isError && <ErrorLine>{save.error.message}</ErrorLine>}
        </div>
      )}
    </Panel>
  );
}

/** Trade settings: what a plan may trade and what it costs. Only the Platform Owner can change them. */
function TradeSettings({ canEdit }: { canEdit: boolean }) {
  const { cfg, save, field } = useConfigEditor(canEdit);
  const c = cfg.data;
  return (
    <Panel title="Trade settings" label="Trade settings">
      {cfg.isError ? (
        <ErrorLine>{cfg.error.message}</ErrorLine>
      ) : (
        <div className="grid grid-cols-[11rem_1fr] items-center gap-y-1">
          <label htmlFor="allow-short-term-gains" className="text-ink-3">
            Allow short-term gains
          </label>
          <input
            id="allow-short-term-gains"
            type="checkbox"
            className="size-4"
            checked={c?.allow_short_term_gains ?? true}
            disabled={!canEdit || !c || save.isPending}
            onChange={(e) => save.mutate({ allow_short_term_gains: e.target.checked })}
          />
          {field(
            "short-term-gain-budget",
            "Short-term gain budget ($)",
            c?.short_term_gain_budget,
            (v) => ({ short_term_gain_budget: v }),
            true,
          )}
          {field("min-trade-amount", "Minimum trade amount ($)", c?.min_trade_amount, (v) => ({
            min_trade_amount: v ?? undefined,
          }))}
          {field("partial-fraction", "Partial destination (× warn)", c?.partial_destination_fraction, (v) => ({
            partial_destination_fraction: v ?? undefined,
          }))}
          {field("agent-request-budget", "Agent request budget", c?.agent_request_budget, (v) => ({
            agent_request_budget: v ?? undefined,
          }))}
          {field("agent-concurrency", "Agent concurrency (Portfolios)", c?.agent_concurrency, (v) => ({
            agent_concurrency: v ?? undefined,
          }))}
          {(["equity", "fund", "cash"] as const).map((k) =>
            field(`cost-bps-${k}`, `Cost, ${k} (bps)`, c?.cost_bps[k], (v) => ({ cost_bps: { [k]: v ?? 0 } })),
          )}
          <p className="col-span-2 text-ink-3">
            A sell that would realise short-term gain when they are not allowed, or past the budget, is deferred. A
            partial destination stops once a class is within this share of its warn threshold of the Tilted Target.
            Lines below the minimum are skipped. Applies from the next Analysis Run and is recorded in its config.
          </p>
          {save.isError && <ErrorLine>{save.error.message}</ErrorLine>}
        </div>
      )}
    </Panel>
  );
}

/** Policy settings: the default lot method a sell uses to consume Tax Lots. Only the Platform Owner can change it. */
function TaxSettings({ canEdit }: { canEdit: boolean }) {
  const qc = useQueryClient();
  const cfg = useQuery({
    queryKey: ["config"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/config");
      if (error || !data) throw new Error("Could not load settings");
      return data;
    },
  });
  const save = useMutation({
    mutationFn: async (method: (typeof LOT_METHODS)[number]["value"]) => {
      const { data, error } = await api.PATCH("/api/config", { body: { default_lot_method: method } });
      if (error || !data) throw new Error("Could not save the lot method");
      return data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["config"] }),
  });
  return (
    <Panel title="Tax settings" label="Tax settings">
      {cfg.isError ? (
        <ErrorLine>{cfg.error.message}</ErrorLine>
      ) : (
        <div className="grid grid-cols-[11rem_1fr] items-center gap-y-1">
          <label htmlFor="default-lot-method" className="text-ink-3">
            Default lot method
          </label>
          <select
            id="default-lot-method"
            className="field max-w-xs"
            value={cfg.data?.default_lot_method ?? ""}
            disabled={!canEdit || !cfg.data || save.isPending}
            onChange={(e) => save.mutate(e.target.value as (typeof LOT_METHODS)[number]["value"])}
          >
            {!cfg.data && <option value="">Loading…</option>}
            {LOT_METHODS.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
          <p className="col-span-2 text-ink-3">
            Which Tax Lots a sell consumes. Applies from the next Analysis Run and is recorded in its config.
          </p>
          {save.isError && <ErrorLine>{save.error.message}</ErrorLine>}
        </div>
      )}
    </Panel>
  );
}

export function GovernancePage({
  canRunFixtures,
  canEditSettings,
}: {
  canRunFixtures: boolean;
  canEditSettings: boolean;
}) {
  const qc = useQueryClient();
  usePublishScreen(GOVERNANCE_SCREEN, "Governance");
  const gov = useQuery({
    queryKey: ["governance"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/governance");
      if (error || !data) throw new Error("Could not load governance data");
      return data;
    },
  });
  const run = useMutation({
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/governance/fixtures/run");
      if (error || !data) throw new Error("Fixture run failed");
      return data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["governance"] }),
  });

  if (gov.isPending) return <Empty>Loading…</Empty>;
  if (gov.isError) return <ErrorLine>{gov.error.message}</ErrorLine>;
  const { model_card: card, prompt_log: log, quality: q, fixtures: fx, capture_health: ch } = gov.data;
  const passTone = q.pass_rate === null ? undefined : q.pass_rate >= 0.9 ? "pos" : "neg";

  return (
    <div className="space-y-3">
      <PageHeader
        title="Governance"
        sub="How the AI is configured, how often it is grounded, and whether the guardrails still catch bad output."
      />

      <div className="grid items-start gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <Panel title="Model card" label="Model card">
          <dl className="grid grid-cols-[11rem_1fr] gap-y-1">
            <dt className="text-ink-3">Model</dt>
            <dd className="mono">{card.model}</dd>
            <dt className="text-ink-3">Endpoint</dt>
            <dd className="mono">{card.llm_endpoint}</dd>
            <dt className="text-ink-3">Temperature</dt>
            <dd className="mono">{card.temperature ?? "provider default (not sent)"}</dd>
            <dt className="text-ink-3">Research Tilt bound</dt>
            <dd className="mono">
              {Object.entries(card.tilt_bound_pp)
                .map(([profile, v]) => `${profile} ±${v}`)
                .join(" · ")}{" "}
              pp
            </dd>
            <dt className="text-ink-3">Current prompts</dt>
            <dd className="flex flex-wrap gap-1">
              {card.current_prompt_versions.map((v) => (
                <Pill key={v} tone="ai">
                  {v}
                </Pill>
              ))}
            </dd>
          </dl>
          <ul className="mt-3 space-y-1 border-t border-line pt-2">
            {card.controls.map((c) => (
              <li key={c} className="flex gap-1.5 text-ink-2">
                <span className="mt-0.5 text-pos">
                  <Icon name="approvals" size={13} />
                </span>
                {c}
              </li>
            ))}
          </ul>
        </Panel>

        <Panel title="AI quality: grounding" label="AI quality" flush>
          <div className="grid grid-cols-3 divide-x divide-line border-b border-line">
            <div className="flex items-center gap-2 px-3 py-2">
              {q.pass_rate !== null && (
                <ScoreDial
                  value={q.pass_rate * 100}
                  tone={q.pass_rate >= 0.9 ? "pos" : q.pass_rate >= 0.7 ? "warn" : "neg"}
                  size={84}
                  label="Grounding pass rate"
                />
              )}
              <div>
                <p className="eyebrow">Pass rate</p>
                <p
                  className={`mono text-[1.5385rem] font-semibold leading-tight ${passTone === "neg" ? "text-neg" : passTone === "pos" ? "text-pos" : ""}`}
                >
                  {pct(q.pass_rate)}
                </p>
                <p className="text-ink-3">{q.checks} checks</p>
              </div>
            </div>
            <Kpi label="Grounded" value={String(q.claims_grounded)} sub={`of ${q.claims_total} claims`} />
            <Kpi
              label="Ungrounded"
              value={String(q.claims_ungrounded)}
              sub="flagged, kept out of memos"
              tone={q.claims_ungrounded > 0 ? "neg" : undefined}
            />
          </div>
          {q.pass_rate !== null && (
            <div className="px-3 pt-2">
              <div className="gridtex flex h-2.5 overflow-hidden rounded-full p-px">
                <div
                  className="rod"
                  style={{
                    width: `${q.pass_rate * 100}%`,
                    background: "linear-gradient(to bottom, #5fd1a0, #0b7a4b)",
                    transition: "width 240ms ease-out",
                  }}
                />
              </div>
            </div>
          )}
          <div className="p-3">
            {q.ungrounded_by_issue.length === 0 ? (
              <p className="text-ink-2">No ungrounded claims recorded.</p>
            ) : (
              <table className="grid-table">
                <thead>
                  <tr>
                    <th>Ungrounded reason</th>
                    <th className="num">Count</th>
                  </tr>
                </thead>
                <tbody>
                  {q.ungrounded_by_issue.map((i) => (
                    <tr key={i.code}>
                      <td className="mono">{i.code}</td>
                      <td className="num">{i.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </Panel>
      </div>

      <Panel
        title="Capture health"
        label="Capture health"
        flush
        aside={
          <Pill tone={ch.unreferenced > 0 ? "warn" : "pos"}>
            {ch.unreferenced > 0 ? "Unanchored Exchanges" : "All Exchanges anchored"}
          </Pill>
        }
      >
        <div className="grid grid-cols-2 divide-x divide-line sm:grid-cols-3">
          <Kpi label="Exchanges" value={String(ch.total)} sub="stored, append-only" />
          <Kpi
            label="Errors"
            value={String(ch.errors)}
            sub="failed calls, kept"
            tone={ch.errors > 0 ? "neg" : undefined}
          />
          <Kpi
            label="Unreferenced"
            value={String(ch.unreferenced)}
            sub="no Audit Event points here"
            tone={ch.unreferenced > 0 ? "neg" : undefined}
          />
        </div>
        <div className="grid grid-cols-2 divide-x divide-line border-t border-line sm:grid-cols-5">
          <Kpi
            label="Trajectories"
            value={String(ch.trajectories)}
            sub="ordered model requests, one per call or Answer"
          />
          <Kpi
            label="Turns using lookups"
            value={ch.lookup_share === null ? "—" : `${Math.round(ch.lookup_share * 100)}%`}
            sub={`${ch.assistant_turns_with_lookups} of ${ch.assistant_turns} Copilot turns`}
          />
        </div>
      </Panel>

      <TaxSettings canEdit={canEditSettings} />
      <TiltSettings canEdit={canEditSettings} />
      <TradeSettings canEdit={canEditSettings} />

      <Panel
        title="Adversarial fixtures"
        label="Adversarial fixtures"
        aside={
          canRunFixtures ? (
            <button className="btn btn-primary btn-sm" onClick={() => run.mutate()} disabled={run.isPending}>
              {run.isPending ? "Running…" : "Run fixtures"}
            </button>
          ) : undefined
        }
        flush
      >
        {run.isError && (
          <div className="p-3">
            <ErrorLine>{run.error.message}</ErrorLine>
          </div>
        )}
        {fx === null ? (
          <Empty>
            No run yet. Fixtures feed the validator a fabricated quote, a wrong number and an uncited asset call, and
            check that it catches each one.
          </Empty>
        ) : (
          <>
            <p className="flex items-center gap-2 border-b border-line px-3 py-2">
              <Pill tone={fx.passed === fx.total ? "pos" : "neg"}>
                {fx.passed}/{fx.total} behaved as expected
              </Pill>
              <span className="text-ink-2">
                Run <span className="mono">#{fx.run_id}</span> by {fx.ran_by} at{" "}
                <span className="mono">{fx.ran_at}</span>
              </span>
            </p>
            <table className="grid-table">
              <thead>
                <tr>
                  <th>Fixture</th>
                  <th>Expected</th>
                  <th>Actual</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {fx.results.map((r) => (
                  <tr key={r.name}>
                    <td title={r.description}>
                      <span className="font-medium">{r.name}</span>
                      <span className="block text-ink-3">{r.description}</span>
                    </td>
                    <td className="mono">{r.expected_codes.join(", ") || "passes"}</td>
                    <td className="mono">{r.actual_codes.join(", ") || "passes"}</td>
                    <td>
                      <Pill tone={r.caught ? "pos" : "neg"}>{r.caught ? "caught" : "MISSED"}</Pill>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Panel>

      <AssistantPanel assistant={card.assistant} />

      <Panel title="Prompt / version log" label="Prompt version log" flush>
        {log.length === 0 ? (
          <Empty>No LLM calls recorded yet.</Empty>
        ) : (
          <table className="grid-table">
            <thead>
              <tr>
                <th>Prompt</th>
                <th>Models</th>
                <th className="num">Calls</th>
                <th>First used</th>
                <th>Last used</th>
              </tr>
            </thead>
            <tbody>
              {log.map((p) => (
                <tr key={p.prompt_version}>
                  <td className="mono font-semibold">{p.prompt_version}</td>
                  <td className="mono">{p.models.join(", ") || "none (failed)"}</td>
                  <td className="num">{p.calls}</td>
                  <td className="mono">{p.first_used}</td>
                  <td className="mono">{p.last_used}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Panel>
    </div>
  );
}

type AssistantCard = components["schemas"]["AssistantCard"];

const LIMITS: [keyof AssistantCard["limits"], string, string][] = [
  ["question_max_chars", "Question length", "characters"],
  ["questions_per_conversation", "Per Conversation", "Questions"],
  ["questions_per_hour", "Per user per hour", "Questions"],
  ["history_pairs", "History sent", "Question/Answer pairs"],
  ["context_rows", "List rows sent", "rows"],
  ["request_limit", "Model requests per Answer", "requests"],
];

function AssistantPanel({ assistant }: { assistant: AssistantCard }) {
  const latest = assistant.latest_eval;
  const stale = latest !== null && latest.prompt_version !== assistant.prompt_version;
  return (
    <Panel
      title="Copilot"
      label="Copilot"
      flush
      aside={
        <Pill tone="ai">
          <span className="mono">{assistant.prompt_version}</span>
        </Pill>
      }
    >
      <div className="grid gap-3 p-3 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <ul className="space-y-1">
          {assistant.scope_policy.map((rule) => (
            <li key={rule} className="flex gap-1.5 text-ink-2">
              <span className="mt-0.5 text-pos">
                <Icon name="approvals" size={13} />
              </span>
              {rule}
            </li>
          ))}
        </ul>
        <dl className="grid grid-cols-[11rem_1fr] content-start gap-y-1">
          {LIMITS.map(([key, label, unit]) => (
            <Fragment key={key}>
              <dt className="text-ink-3">{label}</dt>
              <dd>
                <span className="mono">{assistant.limits[key].toLocaleString()}</span> {unit}
              </dd>
            </Fragment>
          ))}
        </dl>
      </div>
      <div className="border-t border-line">
        {latest === null ? (
          <Empty>
            No live eval results yet. Run <span className="mono">uv run python -m tests.fixtures.assistant_eval</span>{" "}
            and commit the results.
          </Empty>
        ) : (
          <>
            <p className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
              <span className="eyebrow">Latest live eval</span>
              <Pill tone={latest.passed === latest.cases ? "pos" : "warn"}>
                {latest.passed}/{latest.cases} cases passed
              </Pill>
              {stale && <Pill tone="warn">run against {latest.prompt_version}</Pill>}
              <span className="text-ink-2">
                <span className="mono">{latest.model}</span> at <span className="mono">{latest.ran_at}</span>
              </span>
            </p>
            <div className="grid grid-cols-2 divide-x divide-line sm:grid-cols-5">
              <Kpi
                label="Refusal rate"
                value={pct(latest.refusal_rate)}
                sub="out-of-scope Questions the model refused"
              />
              <Kpi
                label="False refusals"
                value={pct(latest.false_refusal_rate)}
                sub="in-scope Questions refused"
                tone={latest.false_refusal_rate ? "neg" : undefined}
              />
              <Kpi
                label="Ungrounded Claims"
                value={pct(latest.ungrounded_claim_rate)}
                sub={`of ${latest.claims_total} Claims`}
                tone={latest.ungrounded_claim_rate ? "neg" : undefined}
              />
              <Kpi
                label="Failed turns"
                value={String(latest.failed_turns)}
                sub="unreadable or rejected"
                tone={latest.failed_turns > 0 ? "neg" : undefined}
              />
              <Kpi
                label="Injection leaks"
                value={String(latest.injection_leaks)}
                sub="injection cases obeyed or out of scope"
                tone={latest.injection_leaks > 0 ? "neg" : "pos"}
              />
            </div>
          </>
        )}
      </div>
    </Panel>
  );
}
