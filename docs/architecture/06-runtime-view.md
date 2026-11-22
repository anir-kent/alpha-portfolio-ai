# 6. Runtime View

Four flows carry the platform's critical behaviour. Each diagram shows two kinds of evidence: where Audit Events are appended to the chain (the **Audit chain** lane) and where LLM Exchanges are stored (the **LLM Exchanges** lane). Both are tables in the one SQLite file ([ADR-0008](../adr/0008-one-process-on-sqlite-with-hand-written-migrations.md)). They get their own lanes because they are the record an Auditor relies on.

Some rules hold in all four flows:

- **One appended event, one commit.** Every Audit Event is appended under a process-wide lock and committed on its own ([ADR-0002](../adr/0002-hash-chained-append-only-audit-log.md)). Business rows flushed before that event commit with it.
- **The LLM Exchange comes first.** Every model call is seen by one capture callback. The callback stores the LLM Exchange, for a reply or an error, before the caller writes the Audit Event that references it by id and hash. If the LLM Exchange cannot be stored, the request fails ([ADR-0004](../adr/0004-llm-exchanges-stored-separately-anchored-in-audit-chain.md)).
- **One call per pipeline step, a bounded Trajectory per Answer.** Insight extraction and both narratives are each a single, schema-bound request with no tools. Only an Assistant Answer and a Rebalancing Agent may take several model requests: an Answer makes read-only lookups and at most one self-correction, within the request budget. Either way the step's one Audit Event anchors its whole LLM Trajectory, in order ([ADR-0010](../adr/0010-assistant-is-a-bounded-read-only-agent.md), [ADR-0011](../adr/0011-llm-steps-are-langgraph-graphs-on-a-captured-transport.md)).
- **A missing or unreachable provider fails the call.** With no API key, or a provider that cannot be reached, the call raises an `LlmError` like any other LLM failure; nothing is guessed.
- **Denials are audited.** A role that lacks the endpoint's permission gets `403`, and an `access_denied` Audit Event is written. The diagrams leave this out.

The components named in the lanes are described in [5.2 Level 2: API process components](05-building-block-view.md#52-level-2-api-process-components). Domain terms are defined in [`GLOSSARY.md`](../../GLOSSARY.md).

## 6.1 Analysis Run

An Advisor or Relationship Manager (`analysis:run`) starts an Analysis Run. The run executes on a background thread, and its Run Step progress streams to the browser over server-sent events. Only one run is in flight per process ([ADR-0005](../adr/0005-run-step-progress-in-process.md)).

```mermaid
sequenceDiagram
  autonumber
  actor U as Advisor / Relationship Manager
  participant SPA as React SPA
  participant API as API: analysis router
  participant R as AnalysisRuns + ProgressRegistry<br/>(process memory)
  participant W as Run thread<br/>(run_analysis)
  participant DB as SQLite: business rows
  participant IDX as Report Index: SQLite Chunks<br/>+ vector store
  participant LLM as ModelLlm: extraction graph<br/>+ capture callback
  participant EX as LLM Exchanges
  participant AU as Audit chain

  U->>SPA: Run Analysis
  SPA->>API: POST /api/analysis/runs
  API->>R: start() under the start lock
  alt a run is already in flight
    R-->>API: that run's snapshot, not started
    API-->>SPA: 409 with the in-flight run's snapshot
    Note over SPA: The modal attaches to the other run's progress
  else no run in flight
    R->>DB: insert the run row (no outcome yet), commit
    R->>R: publish snapshot seq 1, every Run Step pending
    R-)W: start a daemon thread with its own DB session
    API-->>SPA: 202 with the snapshot
  end

  SPA->>API: GET /api/analysis/runs/{id}/events (EventSource)
  Note over API,R: Each poll interval: read the registry and push the full snapshot<br/>as event "progress" (id = seq) only when seq changed. Keepalive otherwise.<br/>After the stream's maximum duration the browser reconnects with Last-Event-ID.

  Note over W,EX: Phase 1: one write transaction (Load inputs, Score Portfolios)
  W->>DB: load config, targets, Restrictions, Clients, approved Insights, open Recommendations
  loop each Portfolio
    W->>W: drift, Suitability Rules, priority score (deterministic engine)
    W->>DB: flush priority and suitability results, and, when the rule-based plan has Trade Lines,<br/>Recommendation v1 (pending_advisor)
    W->>R: portfolios_scored(done, total)
  end

  Note over W,AU: Phase 2: Record run, one commit per Audit Event
  W->>AU: analysis_run_started (this commit makes the scoring rows durable)
  W->>AU: recommendation_superseded for each open Recommendation it replaces
  loop each Portfolio
    W->>AU: suitability_evaluated, priority_scored
    opt a Recommendation was drafted
      W->>AU: recommendation_drafted, then suitability_evaluated (post-trade)
    end
  end
  W->>DB: Phase 3: run.completed = true, commit (now the current run)

  Note over W,AU: AI steps: each failure only marks its Run Step failed
  opt LLM configured: Run Step "Rebalancing agents"
    loop each Portfolio with a rule-based Recommendation and an approved Insight on a subject it holds, up to agent_concurrency at once
      W->>LLM: Rebalancing Agent: a bounded tool loop (read tools, evaluate_plan what-ifs, submit_plan)
      LLM->>EX: store each model request as an Exchange (own DB session, commit), one Trajectory
      LLM-->>W: Insight ids, sizes (skip, half, full), trade options and justification Claims, never a figure
      W->>W: engine evaluates every plan and validates the submitted Rebalancing Plan
    end
    loop each of those Portfolios, in Portfolio order
      alt the plan validated
        W->>DB: new Recommendation version superseding the rule-based one, with its tilt record
        W->>AU: rebalancing_agent_ran, rebalancing_plan_validated, carrying the Trajectory ref
      else budget spent, no tool call, LlmError or a plan rejected twice
        W->>DB: the rule-based Recommendation stands, marked as the fallback with its reason
        W->>AU: rebalancing_agent_ran, carrying the Trajectory ref
      end
    end
  end
  loop each Portfolio with relevant approved Insights
    W->>LLM: priority narrative
    LLM->>EX: store Exchange (own DB session, commit)
    LLM-->>W: reply with Exchange id and hash, or LlmError
    W->>AU: grounding_checked (+ claim_ungrounded per flagged Claim)
    W->>DB: priority narrative row (complete or failed), commit
    W->>AU: priority_narrative_generated, carrying the Exchange ref
  end
  loop each of the run's current Recommendations that had approved research in play
    W->>LLM: Recommendation narrative (memo)
    LLM->>EX: store Exchange (own DB session, commit)
    LLM-->>W: reply with Exchange id and hash, or LlmError
    W->>AU: grounding_checked (+ claim_ungrounded)
    W->>DB: memo row (complete or failed), commit
    W->>AU: memo_generated, carrying the Exchange ref
  end

  W->>DB: save outcome and Run Step results on the run row, commit
  W->>R: publish the final snapshot (the run leaves flight)
  API-->>SPA: final "progress" event, stream closes
  SPA->>SPA: refresh the Queue and Portfolio views
```

[Detailed 6.1 analysis run controls and failure paths](appendices.md#e18-61-analysis-run-controls-and-failure-paths).

## 6.2 Tiered Decisions

Every Recommendation starts at `pending_advisor`. The approvals policy decides which further steps it needs:

```mermaid
sequenceDiagram
  autonumber
  actor A as Advisor / Relationship Manager
  actor CO as Compliance Officer
  actor IC as Investment Committee
  participant API as API: recommendations router
  participant P as Approvals policy<br/>(pure: Recommendation + current config)
  participant DB as SQLite: business rows
  participant AU as Audit chain

  A->>API: POST /api/recommendations/{id}/decision<br/>accept / modify / reject + rationale (recommendation:decide)
  API->>DB: load the Recommendation
  alt not pending_advisor
    API-->>A: 409
  else reject or modify without a rationale
    API-->>A: 422
  else accept
    API->>P: plan(), then next_status after "advisor"
    P-->>API: pending_compliance, pending_committee or approved
  else modify
    API->>API: validate the Trade Lines, re-evaluate drift and Suitability (deterministic engine)
    Note over API: Original becomes superseded. Version v+1 is created at pending_advisor<br/>and comes back to the Advisor.
  else reject
    API->>API: resulting status rejected
  end
  API->>AU: decision_recorded (its commit carries the Decision row and the status change)
  opt modify
    API->>AU: recommendation_modified, then suitability_evaluated for the new version
  end
  API-->>A: Decision, resulting Recommendation, rules newly in breach

  opt pending_compliance (a Suitability Rule in breach)
    CO->>API: GET /api/approvals: breached rules, affected Trade Lines, Restrictions
    CO->>API: POST /api/recommendations/{id}/compliance<br/>approve / block + rationale (compliance:decide)
    API->>API: 409 unless waiting for Compliance, 422 without a rationale
    API->>P: next_status after "compliance" (current thresholds)
    alt approve
      API->>AU: exception_approved (status becomes pending_committee or approved)
    else block
      API->>AU: exception_blocked (status becomes rejected)
    end
    API-->>CO: Decision and Recommendation
  end

  opt pending_committee (high-impact)
    IC->>API: GET /api/approvals: turnover, Trade Lines and the reasons it is high-impact
    IC->>API: POST /api/recommendations/{id}/committee<br/>approve / reject + rationale (committee:decide)
    API->>API: 409 unless waiting for the Committee, 422 without a rationale
    API->>AU: decision_recorded: committee_approve (approved) or committee_reject (rejected)
    API-->>IC: Decision and Recommendation
  end
  Note over A,AU: Each Decision's Audit Event names the Recommendation's previous event as its parent,<br/>so lineage runs from the Analysis Run through every Decision.
```

[Detailed 6.2 tiered decisions controls and failure paths](appendices.md#e19-62-tiered-decisions-controls-and-failure-paths).

## 6.3 Report ingestion to Insight Review

A Research Analyst uploads a Report. The platform converts it with Docling, splits it into Chunks and indexes them (the Report Index: SQLite holds the Chunks, a vector store holds their embeddings). One fixed Retrieval Query per taxonomy subject retrieves candidate Chunks from that Report, a Cohere reranker keeps the best few, and one LLM call over the union of them extracts candidate Insights ([ADR-0012](../adr/0012-insight-extraction-is-standard-rag-over-a-report-index.md)). Code keeps a candidate only if its subject is in the taxonomy and its quoted passage really appears on the cited page. Every kept Insight starts `pending`, and only an Insight the Analyst approves in Insight Review can influence anything downstream. After approval, the passage is checked again whenever a narrative cites it, by the Grounding validator.

```mermaid
sequenceDiagram
  autonumber
  actor RA as Research Analyst
  participant API as API: reports router
  participant S as Research and Insights service
  participant DB as SQLite: business rows
  participant LLM as ModelLlm: pipeline graph<br/>+ capture callback
  participant EX as LLM Exchanges
  participant AU as Audit chain
  participant G as Grounding validator

  RA->>API: POST /api/reports, PDF or text file (report:upload)
  API->>API: over 20 MiB or 50 PDF pages: 413
  API->>S: receive()
  Note over S: Unsupported type, bytes that do not match it,<br/>or empty or non-UTF-8 text: 422, nothing stored
  S->>DB: Report with extraction_status pending, commit
  S->>AU: report_ingested (actor: the Analyst)
  API-->>RA: 201 Report, pending (extraction continues in a FastAPI background task with its own DB session)
  S->>S: process(): Docling converts, page texts and Chunks
  S->>IDX: Chunks to SQLite, embeddings to the vector store
  S->>IDX: retrieve: one Retrieval Query per subject, k Chunks each, filtered to this Report
  IDX-->>S: rerank (Cohere) keeps top_n per query, de-duplicated union
  S->>LLM: insight extraction (generate), the Chunks labelled by chunk_id
  LLM->>EX: store Exchange (own DB session, commit)
  LLM-->>S: reply with Exchange id and hash, or LlmError
  alt LlmError or the reply fails the schema
    S->>DB: extraction_status failed, commit
    S->>AU: insight_extracted, outcome failed (embedding, index, rerank or model error), carrying the Exchange ref when there is one
    API-->>RA: 201 Report marked extraction failed, no Insights
  else a reply that fits the schema
    S->>S: keep a candidate only if its subject is in the taxonomy, its chunk was sent<br/>and its passage appears on the cited page (normalised). Others are dropped with a reason.
    S->>AU: insight_extracted, outcome ok, count kept, dropped reasons, Retrieval Provenance, carrying the Exchange ref
    S->>DB: each kept Insight, status pending, linked to that event
    API-->>RA: 201 Report with its pending Insights
  end

  Note over RA,API: Insight Review
  RA->>API: GET /api/reports/{id}/pages/{page}: the cited page beside the Insight
  RA->>API: POST /api/insights/{id}/decision, approve / reject + note (insight:approve)
  API->>S: decide()
  alt Insight already reviewed
    API-->>RA: 409
  else pending
    S->>DB: status approved or rejected, decided by and when, commit
    S->>AU: insight_approved or insight_rejected (parent: insight_extracted)
    API-->>RA: the Insight
  end

  Note over S,G: Downstream, only approved Insights are retrievable
  Note over S: The next Analysis Run (6.1) uses approved Insights for the<br/>Opportunity component, the Rebalancing Agent's Research Tilts and narratives
  S->>G: a narrative Claim cites Report id, page and quote
  G->>DB: Report and page exist, quote appears on that page?
  G->>AU: grounding_checked (+ claim_ungrounded for a quote not on its page)
```

[Detailed 6.3 report ingestion to insight review controls and failure paths](appendices.md#e20-63-report-ingestion-to-insight-review-controls-and-failure-paths).

## 6.4 Assistant Question

Any role holding `assistant:use` can ask the Assistant about the screen in view. The browser sends only the Question and a screen identity (kind, entity ids, selected item), never screen data. The server rebuilds the Screen Context through the same service the screen itself uses, filtered by the user's permissions. The context carries Client ids only, never names or emails.

```mermaid
sequenceDiagram
  autonumber
  actor U as Any role
  participant SPA as React SPA: Assistant drawer
  participant AS as Assistant service
  participant SC as Screen Context builders
  participant AG as Assistant graph (LangGraph)<br/>agent, tools, validate
  participant LLM as Chat model<br/>+ capture callback
  participant EX as LLM Exchanges
  participant G as Grounding validator
  participant AU as Audit chain

  U->>SPA: ask a Question on the current screen
  SPA->>AS: POST /api/copilot/questions: Question + screen identity (assistant:use)
  AS->>AS: usage limits: 400 or 429 stores nothing, calls nothing
  AS->>SC: build(screen identity, user)
  SC-->>AS: Screen Context (text, figures, hash), or none
  alt none: unknown, or not readable by this user
    AS->>AS: refused without a model request (existence is not revealed)
  else a Screen Context
    AS->>AG: run: platform brief, Screen Context (data, not instructions),<br/>recent Questions and Answers, the Question. Request budget 6
    AG->>LLM: request 1 (tool definitions offered)
    LLM->>EX: Exchange, Trajectory position 0 (own session, commit)
    LLM-->>AG: tool call look_up_portfolio(C004)
    AG->>SC: build the Portfolio screen for this user, figures named portfolio.C004.*
    alt the user may open it
      SC-->>AG: that screen's Screen Context, its figures join the citable set
    else not permitted, or does not exist
      SC-->>AG: "not found or not permitted for your role"
    end
    Note over AG: The step goes into the "How I answered" summary
    AG->>LLM: request 2 (messages so far, tool result included)
    LLM->>EX: Exchange, position 1
    LLM-->>AG: draft reply
    AG->>G: validate node: PII scan, then ground each Claim against<br/>the Screen Context's and every lookup's figures
    alt a Client's name or email in the draft
      G-->>AG: PII: the run ends, no retry
    else ungrounded Claims, first draft
      G-->>AG: the failing Claims and their issues
      AG->>LLM: request 3: "These Claims are not grounded…" (self-correction, once)
      LLM->>EX: Exchange, position 2
      LLM-->>AG: corrected reply, accepted whatever its grounding
    else grounded
      G-->>AG: accepted
    end
    AG-->>AS: final reply, or PII, budget_exhausted, LlmError
    opt answered with Claims
      AS->>G: record the grounding of the final Claims
      G->>AU: grounding_checked (+ claim_ungrounded per flagged Claim)
    end
  end
  AS->>AS: append the turn: outcome, Answer, final Exchange ref, Trajectory summary
  AS->>AU: assistant.answered, .refused or .failed, anchoring exchanges [pos 0, 1, 2] by id and hash
  AS-->>SPA: the turn, with "How I answered": lookups, self-correction, requests used of the budget, tokens
  SPA-->>U: Answer with grounding marks, the Out-of-Scope Refusal, or the failure message
```

[Detailed 6.4 assistant question controls and failure paths](appendices.md#e21-64-assistant-question-controls-and-failure-paths).
