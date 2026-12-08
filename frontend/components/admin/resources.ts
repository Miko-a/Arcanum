export const resources = ['characters', 'weapons', 'artifacts', 'knowledge'] as const;
export type Resource = typeof resources[number];
export type CatalogRecord = { id: number } & Record<string, string | number | null>;
export type Catalog = Record<Resource, CatalogRecord[]>;

type Field = {
  key: string;
  label: string;
  type?: 'text' | 'textarea' | 'number' | 'select';
  required?: boolean;
  max?: number;
  options?: string[];
};

type ResourceInfo = { title: string; singular: string; description: string; fields: Field[]; columns: string[] };

const name: Field = { key: 'name', label: 'Nama', required: true, max: 160 };
const description: Field = { key: 'description', label: 'Deskripsi', type: 'textarea' };
const rarity: Field = { key: 'rarity', label: 'Rarity', required: true, type: 'number', max: 5 };
const weaponType: Field = { key: 'weapon_type', label: 'Jenis senjata', required: true, type: 'select', options: ['Sword', 'Claymore', 'Polearm', 'Bow', 'Catalyst'] };

export const catalogInfo: Record<Resource, ResourceInfo> = {
  characters: {
    title: 'Karakter', singular: 'karakter', description: 'Kelola karakter yang bisa dirujuk oleh rekomendasi build.',
    fields: [name, { key: 'element', label: 'Elemen', type: 'select', required: true, options: ['Pyro', 'Hydro', 'Anemo', 'Electro', 'Dendro', 'Cryo', 'Geo'] }, weaponType, rarity, description],
    columns: ['name', 'element', 'weapon_type', 'rarity'],
  },
  weapons: {
    title: 'Senjata', singular: 'senjata', description: 'Kelola jenis, rarity, dan efek senjata di katalog.',
    fields: [name, weaponType, rarity, description, { key: 'effect', label: 'Efek', type: 'textarea' }],
    columns: ['name', 'weapon_type', 'rarity', 'effect'],
  },
  artifacts: {
    title: 'Artefak', singular: 'set artefak', description: 'Kelola set artefak dan efek dari bonus set.',
    fields: [name, ...[1, 2, 4].map(count => ({ key: `effect_${count}pc`, label: `Efek ${count} bagian`, type: 'textarea' as const }))],
    columns: ['name', 'effect_2pc', 'effect_4pc'],
  },
  knowledge: {
    title: 'Rekomendasi build', singular: 'rekomendasi', description: 'Hubungkan karakter dan item dengan role, ranking, serta sumber rekomendasi.',
    fields: [
      { key: 'role', label: 'Role build', required: true, max: 160 },
      { key: 'rank', label: 'Peringkat', type: 'number', required: true, max: 1000 },
      { key: 'reason', label: 'Alasan', type: 'textarea', required: true },
      { key: 'condition', label: 'Kondisi', type: 'textarea' },
      { key: 'source', label: 'Sumber', required: true, max: 160 },
    ],
    columns: ['character_id', 'item', 'role', 'rank', 'source'],
  },
};
