import { Chat } from "@/components/chat/Chat";
import { ThreadSidebar } from "@/components/chat/ThreadSidebar";
import { TimeTravelRail } from "@/components/chat/TimeTravelRail";

interface Props {
  params: Promise<{ threadId: string }>;
}

export default async function ChatThread({ params }: Props) {
  const { threadId } = await params;
  return (
    <div className="flex h-screen">
      <ThreadSidebar activeThreadId={threadId} />
      <main className="flex-1">
        <Chat threadId={threadId} />
      </main>
      <TimeTravelRail threadId={threadId} />
    </div>
  );
}
