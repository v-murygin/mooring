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
        { text: ["eyebrow", "caption", "meta", "body", "prose", "lead", "title", "display"] },
      ],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
