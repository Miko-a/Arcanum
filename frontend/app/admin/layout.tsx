import { requireIdentity } from '@/lib/auth';
import { AdminShell } from '@/components/admin/admin-shell';
import './admin.css';
export default async function Layout({ children }: { children: React.ReactNode }) {
  const user = await requireIdentity(true);
  return <AdminShell username={user.username}>{children}</AdminShell>;
}
