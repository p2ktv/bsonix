import { ImageResponse } from 'next/og';
import { description } from '@/lib/shared';

export const alt = 'bsonix';
export const size = { width: 1200, height: 630 };
export const contentType = 'image/png';

export default function Image() {
  return new ImageResponse(
    <div
      style={{
        width: '100%',
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'space-between',
        padding: 80,
        background: '#0a0a0a',
        color: '#f5f5f5',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 20, fontSize: 40 }}>
        <svg width="44" height="44" viewBox="0 0 16 16">
          <path d="M5 2H2v12h3M11 2h3v12h-3" fill="none" stroke="#6ee7b7" strokeWidth="1.6" />
          <circle cx="8" cy="8" r="1.6" fill="#6ee7b7" />
        </svg>
        bsonix
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
        <div style={{ fontSize: 76, fontWeight: 600, lineHeight: 1.05, letterSpacing: -2 }}>
          Typed MongoDB models for async Python.
        </div>
        <div style={{ fontSize: 30, color: '#a3a3a3' }}>{description}</div>
      </div>
    </div>,
    size,
  );
}
