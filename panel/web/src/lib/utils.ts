import { clsx, type ClassValue } from "clsx"
import { extendTailwindMerge } from "tailwind-merge"

// tailwind-merge does not know this panel's font-size keys (tailwind.config.js
// `fontSize`), so plain `twMerge` reads `text-body` as a text COLOUR and drops
// it beside `text-primary-foreground`, or drops `text-st-blocked` beside
// `text-caption`. Naming them as sizes keeps one of each, which is the intent.
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [
        { text: ["caption", "meta", "body", "prose", "lead", "title", "display"] },
      ],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/** A folder's own name: the last part of the path, a trailing slash or not;
 *  the path itself when it has no name (`/`). */
export function folderLeaf(path: string): string {
  const parts = path.replace(/\/+$/, '').split('/')
  return parts[parts.length - 1] || path
}

/** What to say for a failed call: the error's own words (core's refusal, as
 *  `ApiError` carries it), else `fallback`. */
export function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback
}
