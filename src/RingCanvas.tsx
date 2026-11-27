import { Canvas } from '@react-three/fiber';
import type { ReactNode } from 'react';
import type { Segment } from './Allocation';

export default function RingCanvas({ segments, select, fallback }: {
  segments: Segment[]; select: (symbol: string) => void; fallback: ReactNode;
}) {
  if (!segments.length) return fallback;
  return <Canvas orthographic camera={{ position: [0, 0, 5], zoom: 65 }} flat frameloop="demand"
    dpr={[1, 1.5]} fallback={fallback}>
    {segments.map(({ symbol, from, to, color }) => {
      const angle = (to - from) * Math.PI * 2;
      const gutter = Math.min(.045, angle / 5);
      return <mesh key={symbol} onClick={(event) => { event.stopPropagation(); select(symbol); }}
        onPointerOver={(event) => { event.stopPropagation(); document.body.style.cursor = 'pointer'; }}
        onPointerOut={() => { document.body.style.cursor = ''; }}>
        <ringGeometry args={[1.03, 1.54, 112, 1, Math.PI / 2 - to * Math.PI * 2 + gutter / 2, angle - gutter]} />
        <meshBasicMaterial color={color} />
      </mesh>;
    })}
  </Canvas>;
}
