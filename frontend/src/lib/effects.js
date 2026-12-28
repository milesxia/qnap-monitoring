// Canvas wallpapers. Both run at most 30 frames per second, scale their
// density with the screen and can draw a single still frame.
import { mixHex, parseColor, rgba } from './wallpaperModel.js'

const FRAME_MS = 1000 / 30
const DEEP = '#020617'

function backdrop(ctx, width, height, colors) {
  const gradient = ctx.createLinearGradient(0, 0, width, height)
  gradient.addColorStop(0, mixHex(colors[0], DEEP, 0.72))
  gradient.addColorStop(0.55, mixHex(colors[1], DEEP, 0.78))
  gradient.addColorStop(1, mixHex(colors[2], DEEP, 0.7))
  ctx.fillStyle = gradient
  ctx.fillRect(0, 0, width, height)
}

function particles(colors) {
  const dot = parseColor(mixHex(colors[0], '#ffffff', 0.55))
  const line = parseColor(mixHex(colors[1], '#ffffff', 0.45))
  let items = []
  return {
    seed(width, height) {
      const count = Math.max(24, Math.min(90, Math.round((width * height) / 18000)))
      items = Array.from({ length: count }, () => ({
        x: Math.random() * width, y: Math.random() * height,
        vx: (Math.random() - 0.5) * 0.03, vy: (Math.random() - 0.5) * 0.03, r: 1 + Math.random() * 1.8,
      }))
    },
    step(dt, width, height) {
      for (const item of items) {
        item.x += item.vx * dt
        item.y += item.vy * dt
        if (item.x < -10) item.x = width + 10
        if (item.x > width + 10) item.x = -10
        if (item.y < -10) item.y = height + 10
        if (item.y > height + 10) item.y = -10
      }
    },
    draw(ctx, width, height) {
      backdrop(ctx, width, height, colors)
      const reach = 130
      ctx.lineWidth = 1
      for (let i = 0; i < items.length; i += 1) {
        for (let j = i + 1; j < items.length; j += 1) {
          const dx = items[i].x - items[j].x
          const dy = items[i].y - items[j].y
          const distance = Math.hypot(dx, dy)
          if (distance < reach) {
            ctx.strokeStyle = rgba(line, 0.28 * (1 - distance / reach))
            ctx.beginPath()
            ctx.moveTo(items[i].x, items[i].y)
            ctx.lineTo(items[j].x, items[j].y)
            ctx.stroke()
          }
        }
      }
      ctx.fillStyle = rgba(dot, 0.85)
      for (const item of items) {
        ctx.beginPath()
        ctx.arc(item.x, item.y, item.r, 0, Math.PI * 2)
        ctx.fill()
      }
    },
  }
}

function stars(colors) {
  let items = []
  let meteor = null
  let nextMeteor = 4000
  return {
    seed(width, height) {
      const count = Math.max(80, Math.min(600, Math.round((width * height) / 2600)))
      items = Array.from({ length: count }, () => ({
        x: Math.random() * width, y: Math.random() * height, r: Math.random() < 0.08 ? 1.4 + Math.random() : 0.4 + Math.random() * 0.8,
        phase: Math.random() * Math.PI * 2, speed: 0.0006 + Math.random() * 0.0018,
      }))
    },
    step(dt, width, height, now) {
      nextMeteor -= dt
      if (!meteor && nextMeteor <= 0) {
        meteor = { x: width * (0.3 + Math.random() * 0.7), y: height * Math.random() * 0.4, life: 0 }
        nextMeteor = 6000 + Math.random() * 9000
      }
      if (meteor) {
        meteor.life += dt
        if (meteor.life > 900) meteor = null
      }
      this.now = now
    },
    draw(ctx, width, height) {
      const sky = ctx.createLinearGradient(0, 0, 0, height)
      sky.addColorStop(0, DEEP)
      sky.addColorStop(1, mixHex(colors[2], DEEP, 0.55))
      ctx.fillStyle = sky
      ctx.fillRect(0, 0, width, height)
      const now = this.now || 0
      for (const star of items) {
        const alpha = 0.35 + 0.65 * Math.abs(Math.sin(star.phase + now * star.speed))
        ctx.fillStyle = `rgba(255,255,255,${alpha.toFixed(3)})`
        ctx.fillRect(star.x, star.y, star.r, star.r)
      }
      if (meteor) {
        const progress = meteor.life / 900
        const x = meteor.x - progress * 260
        const y = meteor.y + progress * 130
        const tail = ctx.createLinearGradient(x, y, x + 120, y - 60)
        tail.addColorStop(0, `rgba(255,255,255,${(0.9 * (1 - progress)).toFixed(3)})`)
        tail.addColorStop(1, 'rgba(255,255,255,0)')
        ctx.strokeStyle = tail
        ctx.lineWidth = 1.6
        ctx.beginPath()
        ctx.moveTo(x, y)
        ctx.lineTo(x + 120, y - 60)
        ctx.stroke()
      }
    },
  }
}

export function createEffect(kind, canvas, colors) {
  const scene = kind === 'stars' ? stars(colors) : particles(colors)
  const ctx = canvas.getContext('2d')
  let width = 0
  let height = 0
  let frame = 0
  let last = 0
  let running = false
  let resizeTimer = 0

  function resize() {
    const ratio = Math.min(window.devicePixelRatio || 1, 2)
    width = canvas.clientWidth || window.innerWidth
    height = canvas.clientHeight || window.innerHeight
    canvas.width = Math.round(width * ratio)
    canvas.height = Math.round(height * ratio)
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
    scene.seed(width, height)
  }

  function loop(now) {
    frame = window.requestAnimationFrame(loop)
    if (now - last < FRAME_MS) return
    scene.step(Math.min(now - last, 100), width, height, now)
    last = now
    scene.draw(ctx, width, height)
  }

  function onResize() {
    window.clearTimeout(resizeTimer)
    resizeTimer = window.setTimeout(() => {
      resize()
      if (!running) scene.draw(ctx, width, height)
    }, 200)
  }

  resize()
  window.addEventListener('resize', onResize)
  return {
    start() {
      if (running) return
      running = true
      last = performance.now()
      frame = window.requestAnimationFrame(loop)
    },
    stop() {
      running = false
      window.cancelAnimationFrame(frame)
    },
    still() {
      this.stop()
      scene.draw(ctx, width, height)
    },
    destroy() {
      this.stop()
      window.clearTimeout(resizeTimer)
      window.removeEventListener('resize', onResize)
    },
  }
}
