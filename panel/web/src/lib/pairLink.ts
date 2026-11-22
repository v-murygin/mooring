type Nav = Pick<Navigator, 'userAgent' | 'maxTouchPoints'>

export function pairLink(server: string, code: string): string {
  return `wm-murygin://pair?server=${encodeURIComponent(server)}&code=${encodeURIComponent(code)}`
}

/** An iPad asks for the desktop site and reports Macintosh, but has touch points. */
export function isMacDesktop(nav: Nav = navigator): boolean {
  return /Macintosh/.test(nav.userAgent) && nav.maxTouchPoints === 0
}
