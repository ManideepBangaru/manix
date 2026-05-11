import { Chat } from "@/components/chat/Chat";
import { ThreadSidebar } from "@/components/chat/ThreadSidebar";

interface Props {
  params: Promise<{ threadId: string }>;
}

export default async function ChatThread({ params }: Props) {
  const { threadId } = await params;
  return (
    <div style={{ flex: 1, display: "flex", minHeight: 0 }} className="fade-in">
      <ThreadSidebar activeThreadId={threadId} />
      <Chat threadId={threadId} />
    </div>
  );
}
