import React from 'react';

// The media card's hover outline, so a card that opens something looks like one.
export function InsightFrame({ children }) {
  return <div className="media-card-hover-outline" style={{ position: 'relative', display: 'flex', flexDirection: 'column', borderRadius: 12 }}>
    {children}
  </div>;
}
