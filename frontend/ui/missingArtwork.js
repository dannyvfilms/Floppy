// What ArtworkImage draws when there is no picture to show, on every platform. It is the same picture as the server's
// IMG_NONE, which image-fallback.js swaps into images that server pages and web media cards draw.
export const missingArtwork = {
  color: '#b5b5b5',
  icon: {
    viewBox: '0 0 32 32',
    root: { fill: 'currentColor', stroke: 'none' },
    children: [{ tag: 'path', children: [], attrs: { d: 'M27.5,5H4.5A1.5,1.5,0,0,0,3,6.5v19A1.5,1.5,0,0,0,4.5,27h23A1.5,1.5,0,0,0,29,25.5V6.5A1.5,1.5,0,0,0,27.5,5ZM26,18.5l-4.794-5.23a.994.994,0,0,0-1.444-.031l-5.348,5.347L19.828,24H17l-4.793-4.793a1,1,0,0,0-1.414,0L6,24V8H26Zm-17.9-6a2.4,2.4,0,1,1,2.4,2.4A2.4,2.4,0,0,1,8.1,12.5Z' } }],
  },
};
