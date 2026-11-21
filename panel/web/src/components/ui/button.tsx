import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/RoundButton.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/PermissionFooter.tsx (MIT)

// Sizes grow to 44px on a coarse pointer (spec 8). The press is Happy's: the
// button dims to 70% for 80ms (`opacity` is in the transition list beside the
// colours the global rule in index.css already animates, or the press would
// snap).
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-body font-medium transition-[color,background-color,border-color,opacity] duration-[80ms] ease-out active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary/90",
        outline: "border border-input bg-transparent hover:bg-well",
        ghost: "hover:bg-well",
        soft: "bg-well hover:bg-border",
        // Filled red is retired: a destructive action is the bad outline.
        destructive:
          "border border-destructive bg-transparent text-destructive hover:bg-destructive/10",
        // The one filled red in the panel, for Confirm's irreversible press only.
        // `primary-foreground`, not `destructive-foreground`: it is white on the
        // dark red of light and ink on the light red of dark, which is the pair
        // that clears 4.5:1 in both themes.
        destructiveSolid: "bg-destructive text-primary-foreground hover:bg-destructive/90",
        link: "text-foreground underline-offset-4 hover:underline",
        // Happy's black "New task" pill: the ink fill, fully round. With
        // `size="icon"` it is the round ink button (compose, send, start).
        pill: "rounded-full bg-primary font-semibold text-primary-foreground hover:bg-primary/90",
        // Happy's permission buttons: transparent with the 1px `--input`
        // boundary (3:1, a transparent control's only edge). The height grows
        // with a wrapped label - see compoundVariants.
        quiet: "border border-input bg-transparent text-foreground hover:bg-well",
      },
      size: {
        sm: "h-8 px-3 text-meta coarse:h-11",
        default: "h-10 px-4 coarse:h-11",
        lg: "h-12 px-6",
        icon: "size-10 coarse:size-11",
        "icon-sm": "size-8 coarse:size-11",
      },
    },
    // A quiet button holds an answer, which can run to two lines: a minimum
    // height instead of the size's fixed one, so the label wraps and the
    // button grows instead of clipping it.
    compoundVariants: [
      {
        variant: "quiet",
        className: "h-auto min-h-9 whitespace-normal py-1.5 coarse:h-auto coarse:min-h-11",
      },
    ],
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "button"
    return (
      <Comp
        className={cn(buttonVariants({ variant, size, className }))}
        ref={ref}
        {...props}
      />
    )
  }
)
Button.displayName = "Button"

export { Button, buttonVariants }
