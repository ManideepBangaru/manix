import { Chat } from "@/components/chat/Chat";

interface Props {
  params: Promise<{ threadId: string }>;
}

export default async function ChatThread({ params }: Props) {
  const { threadId } = await params;
  return <Chat threadId={threadId} />;
}
