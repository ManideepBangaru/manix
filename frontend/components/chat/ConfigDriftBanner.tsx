"use client";

import Link from "next/link";
import { announceNewChat } from "@/lib/chat-nav";
import { useEffect, useState } from "react";
import { threadAgentVersions, type StaleAgent } from "@/lib/control-plane";

interface Props {
  threadId?: string;
}

export function ConfigDriftBanner({ threadId }: Props) {
  const [stale, setStale] = useState<StaleAgent[]>([]);

  useEffect(() => {
    if (!threadId) {
      setStale([]);
      return;
    }
    let cancelled = false;
    threadAgentVersions(threadId)
      .then((res) => {
        if (!cancelled) setStale(res.stale_agents);
      })
      .catch(() => {
        if (!cancelled) setStale([]);
      });
    return () => {
      cancelled = true;
    };
  }, [threadId]);

  if (stale.length === 0) return null;

  const names = stale.map((a) => a.name).join(", ");
  const noun = stale.length === 1 ? "agent has" : "agents have";

  return (
    <div className="rf-drift-banner" role="status">
      <span style={{ flex: 1, wordBreak: "break-word" }}>
        {`The ${names} ${noun} been updated since this chat started — this thread is still using the older version. `}
        <Link href="/chat" className="rf-drift-link" onClick={announceNewChat}>
          Start a new chat
        </Link>
        {" to use the latest."}
      </span>
    </div>
  );
}
