import 'server-only';
import { cookies } from 'next/headers';
import { redirect } from 'next/navigation';
import { api, ApiError } from './api';
import type { Identity } from '@/types/auth';

export async function requireIdentity(admin = false): Promise<Identity> {
  const jar = await cookies();
  const token = jar.get('arcanum_session')?.value;
  if (!token) redirect('/login');
  try {
    return await api<Identity>(admin ? '/admin/me' : '/auth/me', { headers: { Cookie: `arcanum_session=${encodeURIComponent(token)}` } });
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) redirect('/login');
    if (error instanceof ApiError && error.status === 403) redirect('/chat');
    throw error;
  }
}
