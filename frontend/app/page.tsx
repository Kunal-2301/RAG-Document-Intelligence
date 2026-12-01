import { ArrowRight, BrainCircuit, FileSearch, FlaskConical, GitCompareArrows, Layers, Quote, ShieldCheck } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";

const FEATURES = [
  { icon: Quote, title: "Answers you can verify", text: "Every claim is cited to the exact passage. Citations are built from retrieved evidence and validated — invented sources are removed." },
  { icon: Layers, title: "Hybrid retrieval, not just vectors", text: "Dense + full-text search fused with RRF, cross-encoder reranking, MMR diversity, query rewriting and decomposition." },
  { icon: FileSearch, title: "See how every answer was made", text: "The Retrieval Inspector shows rewritten queries, each ranking stage, scores, selected context and citation checks." },
  { icon: GitCompareArrows, title: "Compare, extract, research", text: "Clause-level document diffs, schema-validated extraction, timelines and a research agent with human approval." },
  { icon: FlaskConical, title: "Measured, not assumed", text: "Evaluation datasets with Precision@K, Recall@K, MRR, NDCG, faithfulness and citation metrics. Compare configurations side by side." },
  { icon: ShieldCheck, title: "Built for untrusted documents", text: "Tenant isolation, role-based access and a prompt-injection boundary: document text is data, never instructions." },
];

const PIPELINE = ["Question", "Query planning", "Dense + sparse", "RRF fusion", "Rerank", "MMR", "Context", "Cited answer", "Validation"];

export default function Landing() {
  return (
    <div className="min-h-screen">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-4 py-5 sm:px-6">
        <div className="flex items-center gap-2">
          <span className="flex size-8 items-center justify-center rounded-lg bg-primary text-primary-foreground"><BrainCircuit className="size-4.5" /></span>
          <span className="text-lg font-semibold tracking-tight">DocuMind AI</span>
        </div>
        <nav className="flex items-center gap-2">
          <Button asChild variant="ghost" size="sm"><Link href="/login">Sign in</Link></Button>
          <Button asChild size="sm"><Link href="/register">Get started</Link></Button>
        </nav>
      </header>

      <main>
        <section className="mx-auto max-w-6xl px-4 pb-16 pt-12 sm:px-6 sm:pt-20">
          <p className="text-sm font-medium text-primary">Advanced RAG &amp; document intelligence</p>
          <h1 className="mt-3 max-w-3xl text-4xl font-semibold leading-tight tracking-tight sm:text-5xl">
            Your documents. <span className="text-primary">Connected intelligence.</span>
          </h1>
          <p className="mt-5 max-w-2xl text-lg text-muted-foreground">
            Turn PDFs, contracts, spreadsheets, slides and reports into a knowledge base you can question, compare and audit —
            with evidence-backed answers and citations you can click through to the exact source text.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Button asChild size="lg"><Link href="/register">Create a free workspace <ArrowRight className="size-4" /></Link></Button>
            <Button asChild size="lg" variant="outline"><Link href="/login">Sign in</Link></Button>
          </div>
          <div className="mt-12 overflow-x-auto rounded-xl border bg-card p-4">
            <p className="mb-3 text-xs font-medium uppercase tracking-wider text-muted-foreground">Every answer goes through an observable pipeline</p>
            <ol className="flex min-w-max items-center gap-2 text-sm">
              {PIPELINE.map((s, i) => (
                <li key={s} className="flex items-center gap-2">
                  <span className="rounded-md border bg-secondary px-2.5 py-1">{s}</span>
                  {i < PIPELINE.length - 1 && <ArrowRight className="size-3.5 text-muted-foreground" />}
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section className="border-t bg-secondary/40">
          <div className="mx-auto grid max-w-6xl gap-4 px-4 py-14 sm:grid-cols-2 sm:px-6 lg:grid-cols-3">
            {FEATURES.map((f) => (
              <div key={f.title} className="rounded-xl border bg-card p-5">
                <f.icon className="size-5 text-primary" />
                <h2 className="mt-3 font-medium">{f.title}</h2>
                <p className="mt-1.5 text-sm text-muted-foreground">{f.text}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
          <div className="grid gap-6 md:grid-cols-3">
            {[
              ["11 formats", "PDF (with OCR), DOCX, XLSX, CSV, PPTX, HTML, Markdown, text and images — structure, tables, slides and sheets preserved."],
              ["Runs on a laptop", "CPU embeddings (ONNX), Postgres + pgvector, Redis. Bring OpenAI, Gemini, Anthropic or a local Ollama model — or none."],
              ["Honest by design", "No fake confidence scores: evidence quality comes from reranker relevance and citation validation."],
            ].map(([t, d]) => (
              <div key={t}>
                <p className="text-2xl font-semibold tracking-tight">{t}</p>
                <p className="mt-1.5 text-sm text-muted-foreground">{d}</p>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="border-t py-6 text-center text-xs text-muted-foreground">
        DocuMind AI · Demo content is fictional and clearly labelled.
      </footer>
    </div>
  );
}
