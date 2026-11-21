import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import { Link } from "react-router-dom";
import { api } from "./api/client";
import type { components } from "./api/schema";
import { usePublishScreen, usePublishedScreens, type Published, type Screen } from "./copilotScreen";
import {
  DriftCardView,
  LiveRunCard,
  MemoCardView,
  RiskCardView,
  RunCardView,
  SuitabilityCardView,
  TiltCardView,
  TradeLinesCardView,
} from "./CopilotCards";
import { ScoreBreakdown } from "./QueuePage";
import { CitationChip, Icon, LABEL_TONE, Pill, ScoreDial } from "./ui";

type Turn = components["schemas"]["Turn"];
type Conversation = components["schemas"]["Conversation"];
type ClaimResult = components["schemas"]["ClaimResult"];
type Answer = components["schemas"]["Answer"];
type AttentionCard = components["schemas"]["AttentionCard"];
type ClientChoiceCard = components["schemas"]["ClientChoiceCard"];
type FocusedClient = components["schemas"]["FocusedClient"];
type ConfirmCard = components["schemas"]["ConfirmCard"];
type Decision = "approve" | "reject";

/** What a "Focus on" pill sends: a quick reply like any other, naming the Client by id so the match is exact. */
function focusRequest(clientId: string, name: string | null | undefined): string {
  return name ? `Focus on ${name} (${clientId})` : `Focus on ${clientId}`;
}

function FocusButton({
  clientId,
  name,
  onSend,
  busy,
}: {
  clientId: string;
  name: string | null | undefined;
  onSend: (text: string) => void;
  busy: boolean;
}) {
  return (
    <button
      type="button"
      className="chip chip-function"
      onClick={() => onSend(focusRequest(clientId, name))}
      disabled={busy}
      title="Suggested Function: make this Client the Focused Client"
    >
      <Icon name="chevron" size={11} />
      Focus on {name ?? clientId}
    </button>
  );
}

/** Cached under this key, so logout (which drops every query but "me") clears the Conversation from the page too. */
const CONVERSATION_KEY = ["copilot-conversation"];
const RUNNING_RUN_KEY = ["copilot-running-run"];
const FAILED_MESSAGE = "The Copilot couldn't answer, try again.";
/** A usage limit the server applied (429). Cached so logout clears it with the Conversation; a new login starts a new
 * Conversation, and with it a fresh per-Conversation count. */
const LIMIT_KEY = ["copilot-limit"];

type Limit = { message: string; until: number | null }; // until: epoch ms from Retry-After; null lasts the login

/** The server refused the Question outright (400 too long, 429 a limit), with a plain message. Nothing was stored, so
 * there is no turn to show and retrying the same request won't help. */
class LimitRejection extends Error {
  constructor(
    message: string,
    readonly limit: Limit | null,
  ) {
    super(message);
  }
}

/** A resume the server refused (404, 409): the paused turn was decided or cancelled already. */
class StaleApproval extends Error {}

/** The limit in force, cleared when its Retry-After passes. */
function useLimit(): Limit | null {
  const qc = useQueryClient();
  const { data: limit } = useQuery<Limit | null>({
    queryKey: LIMIT_KEY,
    queryFn: () => null, // set only from a 429; there is nothing to fetch
    staleTime: Infinity,
  });
  useEffect(() => {
    if (!limit || limit.until === null) return;
    const id = window.setTimeout(() => qc.setQueryData(LIMIT_KEY, null), Math.max(limit.until - Date.now(), 0));
    return () => window.clearTimeout(id);
  }, [limit, qc]);
  return limit ?? null;
}

/** How the drawer names a turn's context: the server's label, or for a turn whose screen the user couldn't read
 * (the server names nothing) the identity the browser itself sent. */
function turnLabel(turn: Turn): string {
  return turn.context_label ?? `${turn.screen.kind} ${Object.values(turn.screen.entity_ids).join(", ")}`;
}

function sameScreen(a: Screen, b: Screen): boolean {
  return (
    JSON.stringify([a.kind, a.entity_ids, a.selected_item]) === JSON.stringify([b.kind, b.entity_ids, b.selected_item])
  );
}

/** The context the drawer asks against, among those the screens on display publish. A newly selected item (a Queue
 * row, a Trade Line) takes over, since selecting is how the user says what the Question is about; otherwise the
 * user's own pick, else the broadest. Null off a screen that publishes none. */
function useCurrentScreen(): {
  current: Published | null;
  offered: Published[];
  choose: (kind: Screen["kind"]) => void;
} {
  const offered = usePublishedScreens();
  const [chosen, setChosen] = useState<Screen["kind"] | null>(null);
  // Adjusted while rendering (not in an effect): only a change of selection moves the pick.
  const selection = offered.map((p) => `${p.screen.kind}:${p.screen.selected_item ?? ""}`).join("|");
  const [seenSelection, setSeenSelection] = useState(selection);
  if (selection !== seenSelection) {
    setSeenSelection(selection);
    const selected = offered.filter((p) => p.screen.selected_item).at(-1);
    if (selected) setChosen(selected.screen.kind);
  }
  const current = offered.find((p) => p.screen.kind === chosen) ?? offered[0] ?? null;
  return { current, offered, choose: setChosen };
}

/** Model-written Markdown. Raw HTML in it is dropped, never rendered. */
function AnswerMarkdown({ text }: { text: string }) {
  return (
    <div className="copilot-md">
      <Markdown skipHtml>{text}</Markdown>
    </div>
  );
}

/** The route of the screen each kind of Screen Context is built from, so an engine figure chip can go back to it. */
const SCREEN_ROUTES: Record<Screen["kind"], (ids: Screen["entity_ids"]) => string> = {
  copilot: () => "/queue", // the Copilot page shows no figures of its own: its tools' figures name their screens
  queue: () => "/queue",
  portfolio: (ids) => `/portfolios/${encodeURIComponent(ids.portfolio_id ?? "")}`,
  // The Recommendation is shown on its Portfolio's screen.
  recommendation: (ids) => `/portfolios/${encodeURIComponent(ids.portfolio_id ?? "")}`,
  approvals: () => "/approvals",
  audit: () => "/audit",
  exchanges: () => "/llm-exchanges",
  governance: () => "/governance",
  config: () => "/config",
  health: () => "/health",
};

/** The screens whose figures are named after them, wherever the Question was asked. */
const FIGURE_ROUTES: [prefix: string, route: string][] = [
  ["attention.", "/queue"],
  ["queue.", "/queue"],
  ["approvals.", "/approvals"],
  ["audit.", "/audit"],
  ["model_card.", "/governance"],
];

/** Lookup figures retain their source screen even when the Question was asked elsewhere. A filtered lookup's figures
 * are numbered by its place in the turn (`lookup.2.queue.total_rows`); a Recommendation's sit under its Portfolio. */
function figureRoute(figure: string, screen: Screen): string {
  const name = figure.replace(/^lookup\.\d+\./, "");
  const portfolio = /^portfolio\.([^.]+)\./.exec(name);
  if (portfolio) return `/portfolios/${encodeURIComponent(portfolio[1])}`;
  const named = FIGURE_ROUTES.find(([prefix]) => name.startsWith(prefix));
  return named ? named[1] : SCREEN_ROUTES[screen.kind](screen.entity_ids);
}

/** One Claim with its citation chips: a Report citation opens the quoted passage, an engine figure goes to the screen
 * it came from. A Claim that failed grounding stays in the Answer, marked in place with its reasons. */
function ClaimView({ claim, screen }: { claim: ClaimResult; screen: Screen }) {
  return (
    <li className={claim.grounded ? "" : "copilot-claim-ungrounded"}>
      <span className="text-ink">{claim.text}</span>{" "}
      {!claim.grounded && (
        <Pill tone="neg">
          <Icon name="alert" size={11} />
          ungrounded
        </Pill>
      )}{" "}
      <span className="inline-flex flex-wrap items-start gap-1">
        {claim.citations.map((citation, n) =>
          citation.kind === "report" ? (
            <CitationChip
              key={n}
              kind="report"
              label={`${citation.report_id} p.${citation.page}`}
              quote={citation.quote}
            />
          ) : (
            <Link
              key={n}
              className="chip chip-engine"
              to={figureRoute(citation.figure, screen)}
              title={`Engine figure: ${citation.figure}`}
            >
              <Icon name="spark" size={11} />
              {citation.figure}
            </Link>
          ),
        )}
      </span>
      {claim.issues.map((issue) => (
        <p key={issue.code + issue.message} className="text-neg">
          {issue.message}
        </p>
      ))}
    </li>
  );
}

/** Marks where the Conversation moved to another screen; each earlier turn stays tied to its own context. */
function ContextDivider({ turn }: { turn: Turn }) {
  return (
    <li className="copilot-divider" role="separator" aria-label={`Context changed to ${turnLabel(turn)}`}>
      <span>Context changed · {turnLabel(turn)}</span>
    </li>
  );
}

/** The current screen kind's three Suggested Questions; clicking one asks it like any other Question. */
function SuggestedQuestions({
  kind,
  onAsk,
  busy,
}: {
  kind: Screen["kind"];
  onAsk: (q: string) => void;
  busy: boolean;
}) {
  const suggested = useQuery({
    queryKey: ["copilot-suggested-questions", kind],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/copilot/suggested-questions", { params: { query: { kind } } });
      if (error || !data) throw new Error("Suggested Questions couldn't be loaded.");
      return data.questions;
    },
    staleTime: Infinity, // defined in code next to each Screen Context builder: they change only with a deploy
  });
  if (!suggested.data) return null;
  return (
    <ul className="flex flex-wrap gap-1" aria-label="Suggested Questions">
      {suggested.data.map((q) => (
        <li key={q}>
          <button type="button" className="chip chip-engine" onClick={() => onAsk(q)} disabled={busy}>
            {q}
          </button>
        </li>
      ))}
    </ul>
  );
}

/** The safe failure message with a retry button. Retry asks again as a new turn; the failed one stays in the record. */
function FailedCallout({ message, onRetry, busy }: { message: string; onRetry: () => void; busy: boolean }) {
  return (
    <div className="callout callout-neg flex items-center gap-2">
      <p className="flex-1">{message}</p>
      <button type="button" className="btn btn-sm" onClick={onRetry} disabled={busy}>
        Retry
      </button>
    </div>
  );
}

/** "Who needs attention now": the top of the current Analysis Run's Queue, as the Queue shows it. */
function AttentionCardView({
  card,
  onSend,
  busy,
}: {
  card: AttentionCard;
  onSend: (text: string) => void;
  busy: boolean;
}) {
  return (
    <section className="rounded-lg border border-line p-3" aria-label="Who needs attention now">
      <h3 className="font-semibold text-ink">Who needs attention now</h3>
      <p className="text-ink-3">
        Top {card.rows.length} of {card.total_clients} · Analysis Run {card.run_id}
        {card.as_of && (
          <>
            {" "}
            · as of <span className="mono">{card.as_of}</span>
          </>
        )}
      </p>
      <ol className="mt-2 space-y-3">
        {card.rows.map((r, i) => (
          <li key={r.portfolio_id} className="flex items-start gap-3">
            <ScoreDial value={r.score} size={54} tone={LABEL_TONE[r.label]} label="Priority score" />
            <div className="min-w-0 flex-1 space-y-1">
              <p>
                <span className="mono text-ink-3">{i + 1}.</span>{" "}
                <Link className="font-semibold text-brand hover:underline" to={`/portfolios/${r.portfolio_id}`}>
                  {r.client_name ?? r.client_id}
                </Link>{" "}
                <Pill tone={LABEL_TONE[r.label]}>{r.label}</Pill>{" "}
                <FocusButton clientId={r.client_id} name={r.client_name} onSend={onSend} busy={busy} />
              </p>
              <ScoreBreakdown components={r.components} />
              {r.narrative?.status === "complete" && r.narrative.summary && (
                <p className="text-ink-2">
                  <Pill tone="ai">
                    <Icon name="spark" size={10} />
                    AI
                  </Pill>{" "}
                  {r.narrative.summary}
                </p>
              )}
            </div>
          </li>
        ))}
      </ol>
      <Link className="btn btn-sm mt-3" to={card.link}>
        Open full Queue
      </Link>
    </section>
  );
}

/** The Clients a name matched: the Advisor picks one, which asks the Copilot to focus on it. */
function ClientChoiceCardView({
  card,
  onSend,
  busy,
}: {
  card: ClientChoiceCard;
  onSend: (text: string) => void;
  busy: boolean;
}) {
  return (
    <section className="rounded-lg border border-line p-3" aria-label="Which Client?">
      <h3 className="font-semibold text-ink">Which Client do you mean?</h3>
      <ul className="mt-2 flex flex-wrap gap-1">
        {card.candidates.map((c) => (
          <li key={c.client_id}>
            <FocusButton clientId={c.client_id} name={c.name} onSend={onSend} busy={busy} />{" "}
            <span className="mono text-ink-3">
              {c.client_id} · {c.risk_profile}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The Focused Client the Copilot is working on, with a clear button that asks the Copilot to clear it. */
function FocusChip({ client, onSend, busy }: { client: FocusedClient; onSend: (text: string) => void; busy: boolean }) {
  return (
    <div className="mx-4 mt-2.5 flex w-fit items-center gap-1" role="group" aria-label="Focused Client">
      <Pill tone="info">
        Focused on {client.name ?? client.client_id}
        {client.name && <span className="mono text-ink-3"> {client.client_id}</span>}
      </Pill>
      <button
        type="button"
        className="btn btn-ghost btn-sm"
        onClick={() => onSend("Clear the Focused Client")}
        disabled={busy}
        aria-label="Clear the Focused Client"
      >
        <Icon name="close" size={11} />
      </button>
    </div>
  );
}

/** The pills that end a turn: Suggested Questions (asking) and Suggested Functions (doing), each marked by kind.
 * Clicking either sends its text as the Advisor's next message; the Copilot decides what to do with it. */
function NextSteps({ answer, onSend, busy }: { answer: Answer; onSend: (text: string) => void; busy: boolean }) {
  const pills = [
    ...answer.follow_up_questions.map((text) => ({ text, kind: "Ask" as const })),
    ...(answer.suggested_functions ?? []).map((text) => ({ text, kind: "Do" as const })),
  ];
  if (pills.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1" aria-label="Suggested next steps">
      {pills.map((pill) => (
        <li key={pill.kind + pill.text}>
          <button
            type="button"
            className={pill.kind === "Do" ? "chip chip-function" : "chip chip-engine"}
            onClick={() => onSend(pill.text)}
            disabled={busy}
            title={pill.kind === "Do" ? "Suggested Function: ask the Copilot to do this" : "Suggested Question"}
          >
            <Icon name={pill.kind === "Do" ? "chevron" : "spark"} size={11} />
            <span className="sr-only">{pill.kind === "Do" ? "Suggested Function:" : "Suggested Question:"}</span>
            {pill.text}
          </button>
        </li>
      ))}
    </ul>
  );
}

/** A write the Copilot paused for: nothing happens until the Advisor approves. A reload shows the same card. */
function ConfirmCardView({
  confirm,
  onDecide,
  busy,
}: {
  confirm: ConfirmCard;
  onDecide: (interruptId: string, decision: Decision) => void;
  busy: boolean;
}) {
  return (
    <section className="rounded-lg border border-line p-3" aria-label="Approval needed">
      <h3 className="font-semibold text-ink">Approval needed</h3>
      <p className="mt-1 text-ink-2">{confirm.summary}</p>
      <div className="mt-3 flex gap-2">
        <button
          type="button"
          className="btn btn-primary btn-sm"
          onClick={() => onDecide(confirm.interrupt_id, "approve")}
          disabled={busy}
        >
          Approve
        </button>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => onDecide(confirm.interrupt_id, "reject")}
          disabled={busy}
        >
          Reject
        </button>
      </div>
    </section>
  );
}

function TurnView({
  turn,
  onFollowUp,
  onRetry,
  onDecide,
  busy,
}: {
  turn: Turn;
  onFollowUp: (q: string) => void;
  onRetry: (turn: Turn) => void;
  onDecide: (interruptId: string, decision: Decision) => void;
  busy: boolean;
}) {
  return (
    <li className="space-y-1.5">
      <p className="ml-auto w-fit max-w-[90%] rounded-2xl bg-brand/10 px-3 py-1.5">{turn.question}</p>
      {(turn.cards ?? []).map((card, n) => {
        switch (card.kind) {
          case "who_needs_attention":
            return <AttentionCardView key={n} card={card} onSend={onFollowUp} busy={busy} />;
          case "client_choice":
            return <ClientChoiceCardView key={n} card={card} onSend={onFollowUp} busy={busy} />;
          case "explain_drift":
            return <DriftCardView key={n} card={card} />;
          case "check_risk":
            return <RiskCardView key={n} card={card} />;
          case "check_suitability":
            return <SuitabilityCardView key={n} card={card} />;
          case "suggest_research_tilt":
            return <TiltCardView key={n} card={card} />;
          case "propose_trade_lines":
            return <TradeLinesCardView key={n} card={card} />;
          case "write_memo":
            return <MemoCardView key={n} card={card} />;
          case "run_analysis":
            return <RunCardView key={n} card={card} />;
        }
      })}
      {turn.outcome === "awaiting_approval" && turn.pending_interrupt && (
        <ConfirmCardView confirm={turn.pending_interrupt} onDecide={onDecide} busy={busy} />
      )}
      {turn.outcome === "answered" && turn.answer && (
        <div className="space-y-1.5">
          <AnswerMarkdown text={turn.answer.markdown} />
          {turn.answer.claims.length > 0 && (
            <ul className="copilot-claims" aria-label="Claims">
              {turn.answer.claims.map((c) => (
                <ClaimView key={c.index} claim={c} screen={turn.screen} />
              ))}
            </ul>
          )}
          <NextSteps answer={turn.answer} onSend={onFollowUp} busy={busy} />
        </div>
      )}
      {turn.outcome === "refused" && turn.answer && <p className="callout callout-warn">{turn.answer.markdown}</p>}
      {/* A failed turn shows its Trajectory too: a budget-exhausted one shows every request it used. */}
      {turn.trajectory && (
        <details className="rounded-lg border border-line px-3 py-2 text-ink-3">
          <summary className="cursor-pointer text-ink">How I answered</summary>
          <ol className="mt-2 list-inside list-decimal space-y-1">
            {turn.trajectory.steps.map((step, index) => (
              <li key={index}>
                {step.kind === "model_request" ? (
                  "Model request"
                ) : step.kind === "self_correction" ? (
                  <span className="font-medium text-ink">
                    Self-correction · {step.issue_count} grounding issue{step.issue_count === 1 ? "" : "s"} sent back
                  </span>
                ) : (
                  <>
                    <span className="font-medium text-ink">{step.name}</span>
                    {step.arguments &&
                      ` (${Object.entries(step.arguments)
                        .map(([key, value]) => `${key}: ${value}`)
                        .join(", ")})`}
                    {step.result_summary && ` · ${step.result_summary}`}
                  </>
                )}
              </li>
            ))}
          </ol>
          <p className="mt-2">
            Requests: {turn.trajectory.requests_used} / {turn.trajectory.request_limit}
            {" · "}Tokens: {turn.trajectory.input_tokens} in / {turn.trajectory.output_tokens} out
          </p>
        </details>
      )}
      {turn.outcome === "failed" && (
        <FailedCallout message={turn.message ?? FAILED_MESSAGE} onRetry={() => onRetry(turn)} busy={busy} />
      )}
    </li>
  );
}

/** The Analysis Run the Conversation's running turn waits on, or null. Polled while a request of this page is in flight,
 * and while a run is known (a reload mid-run attaches to it). When a run this page did not ask for ends, the turn that
 * waited on it finishes a moment later on the server, so the Conversation is refetched to pick it up. */
function useRunningRun(requestPending: boolean): number | null {
  const qc = useQueryClient();
  const query = useQuery({
    queryKey: RUNNING_RUN_KEY,
    queryFn: async (): Promise<number | null> => {
      const { data, response } = await api.GET("/api/copilot/run");
      if (response.status === 204) return null;
      return data?.run_id ?? null;
    },
    refetchInterval: (q) => (requestPending || q.state.data != null ? 1000 : false),
    staleTime: 0,
    gcTime: 0, // a later visit asks again rather than trusting what an earlier one saw
    retry: false,
  });
  const runId = query.data ?? null;
  const seen = useRef<number | null>(null);
  useEffect(() => {
    if (runId != null) {
      seen.current = runId;
      return;
    }
    if (seen.current == null || requestPending) return;
    seen.current = null;
    // the run ended while no request of ours carried the turn: it is stored once its last model requests are done
    const timers = [1500, 5000, 15000].map((ms) =>
      setTimeout(() => qc.invalidateQueries({ queryKey: CONVERSATION_KEY }), ms),
    );
    return () => timers.forEach(clearTimeout);
  }, [runId, requestPending, qc]);
  return runId;
}

/** The Conversation, its next steps and the Question box: the same on the Copilot page and in the drawer, which share
 * one Conversation per login. */
function CopilotChat() {
  const { current, offered, choose } = useCurrentScreen();
  const [question, setQuestion] = useState("");
  const qc = useQueryClient();
  // The server keeps the Conversation for the login session, so a reload restores it from here. 204 means none yet.
  const conversation = useQuery({
    queryKey: CONVERSATION_KEY,
    queryFn: async (): Promise<Conversation | null> => {
      const { data, error } = await api.GET("/api/copilot/conversation");
      if (error) throw new Error("The Conversation couldn't be loaded.");
      return data ?? null;
    },
    staleTime: Infinity, // only the Copilot adds turns, and it writes them into the cache itself
  });
  const turns = conversation.data?.turns ?? [];
  const latestTurn = turns.at(-1);
  // Arriving on a Portfolio screen makes its Client the Focused Client from the next turn on, so the chip shows it
  // already (by id until that turn names it). Once a turn was asked there, the chip shows what that turn left.
  const arrivedOn =
    current?.screen.kind === "portfolio" && !(latestTurn && sameScreen(latestTurn.screen, current.screen))
      ? current.screen.entity_ids.portfolio_id
      : undefined;
  const focused: FocusedClient | null = arrivedOn
    ? { client_id: arrivedOn, name: null }
    : (latestTurn?.focused_client ?? null);
  const limit = useLimit();
  const ask = useMutation({
    mutationFn: async ({ question, screen }: { question: string; screen: Screen }) => {
      const { data, error, response } = await api.POST("/api/copilot/questions", { body: { question, screen } });
      if (response.status === 400 || response.status === 429) {
        const message =
          (error && "detail" in error && typeof error.detail === "string" && error.detail) || FAILED_MESSAGE;
        const retryAfter = Number(response.headers.get("Retry-After"));
        const until = retryAfter > 0 ? Date.now() + retryAfter * 1000 : null;
        throw new LimitRejection(message, response.status === 429 ? { message, until } : null);
      }
      if (error || !data) throw new Error(FAILED_MESSAGE);
      return data;
    },
    onError: (e) => {
      if (e instanceof LimitRejection && e.limit) qc.setQueryData<Limit>(LIMIT_KEY, e.limit);
    },
    onSuccess: async (turn) => {
      const known = qc.getQueryData<Conversation | null>(CONVERSATION_KEY);
      // A new message cancels a turn still waiting for approval: the server stored it as cancelled, so refetch.
      if (known && known.turns.at(-1)?.outcome !== "awaiting_approval")
        qc.setQueryData<Conversation>(CONVERSATION_KEY, { ...known, turns: [...known.turns, turn] });
      // The first turn created the Conversation; awaiting the refetch keeps "Thinking…" up until it shows.
      else await qc.invalidateQueries({ queryKey: CONVERSATION_KEY });
    },
  });
  // Approve or Reject resumes the paused turn, which comes back in its place: finished, or paused at another write.
  const decide = useMutation({
    mutationFn: async ({ interruptId, decision }: { interruptId: string; decision: Decision }) => {
      const { data, error, response } = await api.POST("/api/copilot/interrupts/{interrupt_id}/resume", {
        params: { path: { interrupt_id: interruptId } },
        body: { decision },
      });
      if (response.status === 404 || response.status === 409) throw new StaleApproval();
      if (error || !data) throw new Error(FAILED_MESSAGE);
      return data;
    },
    onSuccess: (turn) => {
      const known = qc.getQueryData<Conversation | null>(CONVERSATION_KEY);
      if (known)
        qc.setQueryData<Conversation>(CONVERSATION_KEY, {
          ...known,
          turns: known.turns.map((t) => (t.seq === turn.seq ? turn : t)),
        });
    },
    // A stale card (the Conversation moved on) shows what the server now holds.
    onError: () => qc.invalidateQueries({ queryKey: CONVERSATION_KEY }),
  });
  // While a turn waits on an Analysis Run it started, the run's id says which stream the progress card attaches to. The
  // request stays open until the run ends, so this asks beside it, and once on arrival: a reload finds the run still going.
  const running = useRunningRun(ask.isPending || decide.isPending);
  // Nothing can be asked while a request is in flight or a limit applies.
  const blocked = ask.isPending || decide.isPending || running != null || limit !== null;
  const send = () => {
    const q = question.trim();
    if (!q || !current || blocked) return;
    // Clearing only here keeps whatever is being typed when a retry lands.
    ask.mutate({ question: q, screen: current.screen }, { onSuccess: () => setQuestion("") });
  };
  // A Suggested Question or a follow-up is asked as is, about the current screen, leaving the Question box alone.
  const askNow = (q: string) => {
    if (current && !blocked) ask.mutate({ question: q, screen: current.screen });
  };
  // The same Question and screen identity as the failed turn, even after moving to another screen.
  const retry = (turn: Turn) => {
    if (!blocked) ask.mutate({ question: turn.question, screen: turn.screen });
  };
  return (
    <>
      {offered.length > 1 && (
        <div className="seg mx-4 mt-2.5 w-fit" role="group" aria-label="Ask about">
          {offered.map((p) => (
            <button
              key={p.screen.kind}
              type="button"
              aria-pressed={p.screen.kind === current?.screen.kind}
              onClick={() => choose(p.screen.kind)}
            >
              {p.label}
            </button>
          ))}
        </div>
      )}
      {focused && <FocusChip client={focused} onSend={askNow} busy={blocked || !current} />}
      <div className="flex-1 overflow-y-auto p-4">
        {conversation.isError && <p className="callout callout-neg mb-3">{conversation.error.message}</p>}
        {turns.length === 0 && !ask.isPending && !conversation.isPending && (
          <p className="text-ink-3">
            Ask about the data on this screen. The Copilot explains engine figures; it gives no investment advice and
            changes nothing.
          </p>
        )}
        <ol className="space-y-4">
          {turns.map((t, i) => (
            <Fragment key={t.seq}>
              {i > 0 && !sameScreen(turns[i - 1].screen, t.screen) && <ContextDivider turn={t} />}
              <TurnView
                turn={t}
                onFollowUp={askNow}
                onRetry={retry}
                onDecide={(interruptId, decision) => decide.mutate({ interruptId, decision })}
                busy={blocked || !current}
              />
            </Fragment>
          ))}
        </ol>
        {running != null && (
          <div className="mt-4">
            <LiveRunCard key={running} runId={running} />
          </div>
        )}
        <div aria-live="polite">
          {(ask.isPending || decide.isPending) && <p className="mt-3 text-ink-3">Thinking…</p>}
          {decide.error instanceof StaleApproval && (
            <p className="callout callout-warn mt-3">That request was already decided or cancelled.</p>
          )}
          {decide.isError && !(decide.error instanceof StaleApproval) && (
            <p className="callout callout-neg mt-3">{decide.error.message}</p>
          )}
          {limit ? (
            <p className="callout callout-warn mt-3" role="status">
              {limit.message}
            </p>
          ) : ask.error instanceof LimitRejection ? (
            // A limit's own message shows above while it applies; once it lifts, the old 429 is no longer news.
            !ask.error.limit && <p className="callout callout-neg mt-3">{ask.error.message}</p>
          ) : (
            ask.isError && (
              <div className="mt-3">
                {/* The request never became a turn (network or server error): retry sends the same Question again. */}
                <FailedCallout message={ask.error.message} onRetry={() => ask.mutate(ask.variables)} busy={false} />
              </div>
            )
          )}
        </div>
      </div>
      <form
        className="space-y-2 border-t border-line p-3"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        {current && <SuggestedQuestions kind={current.screen.kind} onAsk={askNow} busy={blocked} />}
        <label className="label">
          Question
          <textarea
            className="field min-h-[4.5rem]"
            value={question}
            disabled={!current || limit !== null}
            placeholder={
              limit
                ? "Asking is paused by a usage limit"
                : current
                  ? `Ask about ${current.label}`
                  : "Open the Queue or a Portfolio to ask about it"
            }
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
        </label>
        <button className="btn btn-primary w-full" disabled={!current || !question.trim() || blocked}>
          Send
        </button>
      </form>
    </>
  );
}

/** The Copilot drawer: a collapsible, non-modal panel in the app shell that stays open across navigation. */
export function CopilotDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const offered = usePublishedScreens();
  const label = offered[0]?.label;
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  return (
    <aside id="copilot-drawer" className="copilot panel" aria-label="Copilot" hidden={!open}>
      <div className="panel-head !px-4 !py-2.5">
        <Icon name="spark" />
        <div className="min-w-0">
          <h2 className="!text-[1.0769rem]">Copilot</h2>
          <p className="truncate text-ink-3" aria-live="polite">
            {label ?? "No context on this screen"}
          </p>
        </div>
        <button type="button" className="btn btn-ghost btn-sm ml-auto" onClick={onClose} aria-label="Close Copilot">
          <Icon name="close" />
        </button>
      </div>
      <CopilotChat />
    </aside>
  );
}

const COPILOT_SCREEN: Screen = { kind: "copilot", entity_ids: {}, selected_item: null };

/** The Advisor's landing screen: chat only, continuing the same Conversation as the drawer on every other screen. */
export function CopilotPage() {
  usePublishScreen(COPILOT_SCREEN, "Copilot");
  return (
    <section className="copilot-page panel" aria-label="Copilot">
      <div className="panel-head !px-4 !py-2.5">
        <Icon name="spark" />
        <h1 className="!text-[1.0769rem]">Copilot</h1>
      </div>
      <CopilotChat />
    </section>
  );
}
