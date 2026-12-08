import { requireIdentity } from '@/lib/auth';
import { ChatPage } from '@/components/chat/chat-page';
export default async function Chat() { return <ChatPage user={await requireIdentity()} />; }
