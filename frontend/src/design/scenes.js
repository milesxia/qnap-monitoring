// Colours of the drawn landscapes: sky, three ridges, two layers of water, sun.
export const SCENE_COLORS = {
  hills: { dark: ['#3a6a88', '#36627e', '#315a73', '#2f6070', '#366a74', '#3c727b', '#f6dcb2'], light: ['#dbe9f1', '#cddfe9', '#bfd5e1', '#b3ccd6', '#a9c6cd', '#9fbfc6', '#ffe3b5'] },
  wheat: { dark: ['#785a32', '#6f522c', '#654a26', '#5c4321', '#654b26', '#6e522a', '#ffe3a8'], light: ['#f7ecd6', '#f0dfbd', '#e8d2a5', '#dfc58f', '#d8bb80', '#d0b173', '#fff8e6'] },
  night: { dark: ['#1a2542', '#161f39', '#121a30', '#0f1628', '#1a2643', '#1f2e4f', '#e9edf8'], light: ['#dfe3f2', '#cfd6ea', '#bfc8e1', '#b0bbd8', '#a9b6d4', '#a0afcf', '#ffffff'] },
  pines: { dark: ['#456b5e', '#3e6156', '#36554b', '#2e4a41', '#335248', '#39594f', '#f3e6c0'], light: ['#e0ebe4', '#cfdfd5', '#bdd2c5', '#abc4b5', '#a2bdad', '#99b6a5', '#fff3cf'] },
}
export const STARS = Array.from({ length: 26 }, (_, index) => ({
  x: (index * 379) % 1440, y: 20 + ((index * 167) % 330), r: 0.8 + (index % 3) * 0.5, delay: `${-(index % 9) * 0.7}s`,
}))
