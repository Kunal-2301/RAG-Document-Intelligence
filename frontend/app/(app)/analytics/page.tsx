"use client";

import { AnalyticsView } from "@/components/analytics-view";
import { PageHeader } from "@/components/common";

export default function AnalyticsPage() {
  return (
    <div>
      <PageHeader title="Analytics" description="Document processing, retrieval activity and model usage — computed from real records in this workspace." />
      <AnalyticsView />
    </div>
  );
}
