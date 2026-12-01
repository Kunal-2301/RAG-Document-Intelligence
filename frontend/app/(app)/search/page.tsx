"use client";

import { PageHeader } from "@/components/common";
import { SearchPanel } from "@/components/search-panel";

export default function SearchPage() {
  return (
    <div>
      <PageHeader title="Search" description="Semantic, keyword and hybrid search with reranking, filters and highlighted matches. Open any result in the document viewer." />
      <SearchPanel />
    </div>
  );
}
