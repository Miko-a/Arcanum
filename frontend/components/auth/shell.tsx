import type { Identity } from '@/types/auth';
import { Logout } from './logout';
export function AuthShell({ user, children }: { user: Identity; children: React.ReactNode }) {
  return <div className="shell"><aside aria-label="Akun"><header><p className="brand">Arcanum</p><p>Genshin Build Advisor</p></header><footer><p className="identity">{user.username}</p><p>{user.role === 'admin' ? 'Administrator' : 'User'}</p><Logout /></footer></aside><main>{children}</main></div>;
}
