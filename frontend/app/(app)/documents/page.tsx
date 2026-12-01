"use client";

import { Upload } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { PageHeader } from "@/components/common";
import { DocumentTable, UploadDialog } from "@/components/documents";
import { Button } from "@/components/ui/button";
import { useDocumentEvents } from "@/hooks/use-live";
import { useAuth } from "@/lib/auth";

function UploadFromQuery({ onOpen }: { onOpen: () => void }) {
  const sp = useSearchParams();
  const router = useRouter();
  useEffect(() => {
    if (sp.get("upload") === "1") {
      onOpen();
      router.replace("/documents");
    }
  }, [sp, onOpen, router]);
  return null;
}

export default function DocumentsPage() {
  const [open, setOpen] = useState(false);
  const { canWrite } = useAuth();
  useDocumentEvents();
  return (
    <div>
      <PageHeader
        title="Document library"
        description="All documents in this workspace. Processing status updates live."
        actions={canWrite && <Button onClick={() => setOpen(true)}><Upload className="size-4" /> Upload</Button>}
      />
      <Suspense fallback={null}><UploadFromQuery onOpen={() => setOpen(true)} /></Suspense>
      <DocumentTable onUpload={canWrite ? () => setOpen(true) : undefined} />
      <UploadDialog open={open} onOpenChange={setOpen} />
    </div>
  );
}
