import { AdminShell } from "@/components/admin/AdminShell";
import { Chat } from "@/components/chat/Chat";

interface Props {
  params: Promise<{ threadId: string }>;
}

export default async function ChatThread({ params }: Props) {
  const { threadId } = await params;
  return (
    <AdminShell>
      <Chat threadId={threadId} />
    </AdminShell>
  );
}
