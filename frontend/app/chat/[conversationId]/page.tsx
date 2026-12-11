import { notFound } from 'next/navigation';
import { requireIdentity } from '@/lib/auth';
import { ChatPage } from '@/components/chat/chat-page';

export default async function ConversationPage({ params }: { params: Promise<{ conversationId: string }> }) {
  const user = await requireIdentity();
  const { conversationId } = await params;
  const id = Number(conversationId);
  if (!/^[1-9][0-9]*$/.test(conversationId) || !Number.isSafeInteger(id)) notFound();
  return <ChatPage key={id} user={user} conversationId={id} />;
}
