import React, { useEffect, useState } from 'react';

/**
 * Componente de Avatar Plug-and-Play:
 * - Se o contato tiver frames (idle, blink, mid, ooh, wide), anima boca e piscada automaticamente.
 * - Se tiver apenas 1 foto (idle), reage com brilho e escala suave à voz.
 * - Se não tiver foto ainda, renderiza iniciais estilizadas com aura reativa.
 */
export function PlugAvatar({
  contact,
  level = 0,
  size = 112,
  rounded = '50%',
  showLedBars = false,
}) {
  const [blinking, setBlinking] = useState(false);

  const speaking = level > 0.08;
  const avatar = contact?.avatar || {};
  const hasImage = Boolean(avatar.idle);
  const accent = contact?.color || '#a5ff5b';

  useEffect(() => {
    if (!avatar.blink || size < 48) return;
    let alive = true;
    let t1;
    let t2;
    const schedule = () => {
      const wait = 2600 + Math.random() * 2600;
      t1 = setTimeout(() => {
        if (!alive) return;
        setBlinking(true);
        t2 = setTimeout(() => {
          if (!alive) return;
          setBlinking(false);
          schedule();
        }, 140);
      }, wait);
    };
    schedule();
    return () => {
      alive = false;
      clearTimeout(t1);
      clearTimeout(t2);
    };
  }, [avatar.blink]);

  let viseme = 'idle';
  if (level >= 0.42 && avatar.wide) viseme = 'wide';
  else if (level >= 0.14 && avatar.mid) viseme = 'mid';
  else if (level >= 0.14 && avatar.wide) viseme = 'wide';
  else if (blinking && avatar.blink) viseme = 'blink';

  const ledCount = 7;
  const activeLeds = speaking ? Math.max(1, Math.min(ledCount, Math.round(level * ledCount * 1.2))) : 0;

  return (
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: showLedBars ? 14 : 0 }}>
      {showLedBars && (
        <div style={{ display: 'flex', flexDirection: 'column-reverse', gap: 4, height: size * 0.78, justifyContent: 'center' }}>
          {Array.from({ length: ledCount }).map((_, idx) => {
            const on = idx < activeLeds;
            const c = idx >= 5 ? '#facc15' : accent;
            return (
              <div
                key={idx}
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: 2,
                  background: on ? c : '#17261d',
                  boxShadow: on ? `0 0 8px ${c}` : 'none',
                  transition: 'background 0.06s linear',
                }}
              />
            );
          })}
        </div>
      )}

      <div
        style={{
          position: 'relative',
          padding: size >= 70 ? 3.5 : 2,
          borderRadius: rounded,
          background: speaking ? accent : '#223340',
          boxShadow: speaking ? `0 0 24px ${accent}55` : 'none',
          transform: speaking ? `translateY(${-1 - level * 3}px) scale(${1 + level * 0.045})` : 'scale(1)',
          transition: 'transform 0.08s ease-out, box-shadow 0.15s ease, background 0.15s ease',
          flexShrink: 0,
        }}
      >
        <div
          style={{
            position: 'relative',
            width: size,
            height: size,
            borderRadius: rounded,
            overflow: 'hidden',
            background: '#0c141a',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            userSelect: 'none',
          }}
        >
          {hasImage ? (
            <>
              <img
                src={avatar.idle}
                alt={contact?.name || 'Avatar'}
                draggable={false}
                style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', objectPosition: 'center 22%' }}
              />
              {avatar.blink && (
                <img
                  src={avatar.blink}
                  alt=""
                  draggable={false}
                  style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    objectPosition: 'center 22%',
                    opacity: viseme === 'blink' ? 1 : 0,
                  }}
                />
              )}
              {avatar.mid && (
                <img
                  src={avatar.mid}
                  alt=""
                  draggable={false}
                  style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    objectPosition: 'center 22%',
                    opacity: viseme === 'mid' ? 1 : 0,
                    transition: 'opacity 25ms linear',
                  }}
                />
              )}
              {avatar.wide && (
                <img
                  src={avatar.wide}
                  alt=""
                  draggable={false}
                  style={{
                    position: 'absolute',
                    inset: 0,
                    width: '100%',
                    height: '100%',
                    objectFit: 'cover',
                    objectPosition: 'center 22%',
                    opacity: viseme === 'wide' ? 1 : 0,
                    transition: 'opacity 25ms linear',
                  }}
                />
              )}
            </>
          ) : (
            <span
              style={{
                fontSize: Math.max(12, Math.round(size * 0.34)),
                fontWeight: 800,
                color: accent,
                letterSpacing: '0.03em',
              }}
            >
              {contact?.initials || '??'}
            </span>
          )}
        </div>
      </div>

      {showLedBars && (
        <div style={{ display: 'flex', flexDirection: 'column-reverse', gap: 4, height: size * 0.78, justifyContent: 'center' }}>
          {Array.from({ length: ledCount }).map((_, idx) => {
            const on = idx < Math.max(0, activeLeds - (idx % 2));
            const c = idx >= 5 ? '#facc15' : accent;
            return (
              <div
                key={idx}
                style={{
                  width: 7,
                  height: 7,
                  borderRadius: 2,
                  background: on ? c : '#17261d',
                  boxShadow: on ? `0 0 8px ${c}` : 'none',
                  transition: 'background 0.06s linear',
                }}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}
