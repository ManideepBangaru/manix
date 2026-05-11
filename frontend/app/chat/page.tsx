import { Chat } from "@/components/chat/Chat";
import { ThreadSidebar } from "@/components/chat/ThreadSidebar";

export default function ChatHome() {
  return (
    <div style={{ flex: 1, display: "flex", minHeight: 0 }} className="fade-in">
      <ThreadSidebar />
      <Chat />
    </div>
  );
}
