import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

// Sizes grow to 44px on a coarse pointer (spec 7). The press is a 0.98 scale;
// `transform` is named in the transition list beside the colours the global
// rule in index.css already animates, or the press would snap.
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-body font-medium transition-[color,background-color,border-color,opacity,transform] duration-[80ms] ease-out active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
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
      },
      size: {
        sm: "h-8 px-3 text-meta coarse:h-11",
        default: "h-10 px-4 coarse:h-11",
        lg: "h-12 px-6",
        icon: "size-10 coarse:size-11",
      },
    },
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
