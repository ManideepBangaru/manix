import { Chat } from "@/components/chat/Chat";
import { ThreadSidebar } from "@/components/chat/ThreadSidebar";

export default function ChatHome() {
  return (
    <div className="flex h-screen">
      <ThreadSidebar />
      <main className="flex-1">
        <Chat />
      </main>
    </div>
  );
}
