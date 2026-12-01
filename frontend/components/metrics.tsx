"use client";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { ms, num, pct } from "@/lib/format";
import { cn } from "@/lib/utils";

export const METRIC_INFO: Record<string, { label: string; desc: string; kind: "ratio" | "count" | "ms" | "score" }> = {
  composite: { label: "Composite", desc: "Mean of hit@5, MRR, NDCG@5, faithfulness, fact recall and citation validity (used to rank configurations).", kind: "ratio" },
  mrr: { label: "MRR", desc: "Mean reciprocal rank of the first relevant chunk.", kind: "score" },
  "hit@1": { label: "Hit@1", desc: "Share of questions with a relevant chunk ranked first.", kind: "ratio" },
  "hit@3": { label: "Hit@3", desc: "Share of questions with a relevant chunk in the top 3.", kind: "ratio" },
  "hit@5": { label: "Hit@5", desc: "Share of questions with a relevant chunk in the top 5.", kind: "ratio" },
  "hit@10": { label: "Hit@10", desc: "Share of questions with a relevant chunk in the top 10.", kind: "ratio" },
  "precision@5": { label: "Precision@5", desc: "Relevant chunks among the top 5.", kind: "ratio" },
  "recall@5": { label: "Recall@5", desc: "Relevant chunks retrieved in the top 5 / all relevant (pooled).", kind: "ratio" },
  "ndcg@5": { label: "NDCG@5", desc: "Rank-discounted gain vs. the ideal ordering.", kind: "score" },
  "ndcg@10": { label: "NDCG@10", desc: "Rank-discounted gain vs. the ideal ordering (top 10).", kind: "score" },
  "doc_recall@5": { label: "Doc recall@5", desc: "Expected documents found in the top 5.", kind: "ratio" },
  faithfulness: { label: "Faithfulness", desc: "Answer sentences lexically supported by the retrieved context.", kind: "ratio" },
  answer_relevance: { label: "Answer relevance", desc: "Embedding similarity between question and answer.", kind: "score" },
  context_relevance: { label: "Context relevance", desc: "Selected passages above the relevance threshold.", kind: "ratio" },
  context_precision: { label: "Context precision", desc: "Selected passages that are labelled relevant.", kind: "ratio" },
  citation_validity: { label: "Citation validity", desc: "Cited claims supported by their cited source.", kind: "ratio" },
  citation_coverage: { label: "Citation coverage", desc: "Factual sentences carrying a valid citation.", kind: "ratio" },
  citation_precision: { label: "Citation precision", desc: "Cited sources that are labelled relevant.", kind: "ratio" },
  fact_recall: { label: "Fact recall", desc: "Expected facts present in the answer (completeness).", kind: "ratio" },
  answer_f1: { label: "Answer F1", desc: "Token F1 against the expected answer.", kind: "score" },
  judge_faithfulness: { label: "Judge: faithfulness", desc: "Optional LLM judge (1–5 normalised).", kind: "score" },
  judge_correctness: { label: "Judge: correctness", desc: "Optional LLM judge (1–5 normalised).", kind: "score" },
  judge_completeness: { label: "Judge: completeness", desc: "Optional LLM judge (1–5 normalised).", kind: "score" },
  unsupported_claims: { label: "Unsupported claims", desc: "Average answer sentences without support (hallucination indicator).", kind: "count" },
  ungrounded_numbers: { label: "Ungrounded numbers", desc: "Average numbers in the answer absent from the context.", kind: "count" },
  invalid_citations: { label: "Invalid citations", desc: "Average citations to sources that were not retrieved.", kind: "count" },
  declares_insufficient: { label: "Declared insufficient", desc: "Share of answers stating the evidence is insufficient.", kind: "ratio" },
  latency_ms: { label: "Latency", desc: "Average end-to-end time per question.", kind: "ms" },
  retrieval_ms: { label: "Retrieval time", desc: "Average retrieval pipeline time.", kind: "ms" },
};

export const GROUPS: { title: string; keys: string[] }[] = [
  { title: "Retrieval", keys: ["hit@1", "hit@3", "hit@5", "hit@10", "mrr", "ndcg@5", "ndcg@10", "precision@5", "recall@5", "doc_recall@5"] },
  { title: "Answer quality", keys: ["faithfulness", "fact_recall", "answer_f1", "answer_relevance", "context_relevance", "context_precision", "judge_faithfulness", "judge_correctness", "judge_completeness"] },
  { title: "Citations", keys: ["citation_validity", "citation_coverage", "citation_precision"] },
  { title: "Hallucination indicators", keys: ["unsupported_claims", "ungrounded_numbers", "invalid_citations", "declares_insufficient"] },
  { title: "Performance", keys: ["latency_ms", "retrieval_ms"] },
];

export const LOWER_IS_BETTER = new Set(["latency_ms", "retrieval_ms", "unsupported_claims", "ungrounded_numbers", "invalid_citations", "total_ms"]);

export function fmtMetric(key: string, v: number | null | undefined) {
  const kind = METRIC_INFO[key]?.kind ?? (key.endsWith("_ms") ? "ms" : "score");
  if (v == null) return "—";
  if (kind === "ratio") return pct(v, 1);
  if (kind === "ms") return ms(v);
  if (kind === "count") return num(v, 2);
  return num(v, 3);
}

export function MetricLabel({ k }: { k: string }) {
  const info = METRIC_INFO[k];
  if (!info) return <>{k}</>;
  return (
    <Tooltip>
      <TooltipTrigger asChild><span className="cursor-help underline decoration-dotted underline-offset-2">{info.label}</span></TooltipTrigger>
      <TooltipContent className="max-w-xs">{info.desc}</TooltipContent>
    </Tooltip>
  );
}

export function MetricGrid({ metrics }: { metrics: Record<string, number> }) {
  return (
    <div className="space-y-4">
      {GROUPS.map((g) => {
        const keys = g.keys.filter((k) => metrics[k] != null);
        if (!keys.length) return null;
        return (
          <div key={g.title}>
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{g.title}</p>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
              {keys.map((k) => (
                <div key={k} className="rounded-lg border bg-card p-3">
                  <p className="text-xs text-muted-foreground"><MetricLabel k={k} /></p>
                  <p className={cn("mt-1 text-lg font-semibold tabular-nums")}>{fmtMetric(k, metrics[k])}</p>
                  {metrics[`${k}__n`] != null && <p className="text-[0.65rem] text-muted-foreground">n={metrics[`${k}__n`]}</p>}
                </div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
