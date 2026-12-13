export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: string) { super(message); }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const base = process.env.NEXT_PUBLIC_API_URL;
  if (!base) throw new ApiError(0, 'Alamat API belum dikonfigurasi.');
  let response: Response;
  try {
    response = await fetch(`${base.replace(/\/$/, '')}${path}`, {
      ...options, credentials: 'include', cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Arcanum-Request': '1', ...options.headers },
    });
  } catch { throw new ApiError(0, 'Server tidak dapat dihubungi. Coba lagi.'); }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === 'string' ? body.detail : undefined;
    throw new ApiError(response.status, response.status === 401 ? 'Username atau password salah, atau sesi sudah berakhir.' : response.status === 429 ? 'Terlalu banyak percobaan. Coba lagi dalam 15 menit.' : 'Permintaan gagal. Silakan coba lagi.', detail);
  }
  return response.status === 204 ? undefined as T : response.json();
}
