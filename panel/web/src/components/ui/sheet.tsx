import * as React from "react"
import * as DialogPrimitive from "@radix-ui/react-dialog"
import { X } from "lucide-react"

import { DialogOverlay } from "@/components/ui/dialog"
import { returnFocus } from "@/components/ui/returnFocus"
import { cn } from "@/lib/utils"

// A Radix Dialog drawn as a sheet (spec 4, Happy's AgentQuestionModal /
// PickerSheet): under 768 a bottom sheet with a grabber and 24px top corners,
// at most 85% of the dynamic viewport, padded above the home indicator; from
// 768 a 420px drawer on the right edge, padded below the status bar in a
// standalone app. Both sit on the sidebar plane, so grouped cards (`bg-card`)
// inside read as they do in the sidebar. Always give it a SheetTitle - Radix
// names the dialog from it.

const Sheet = DialogPrimitive.Root

const SheetTrigger = DialogPrimitive.Trigger

const SheetClose = DialogPrimitive.Close

const SheetContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content>
>(({ className, children, onOpenAutoFocus, onCloseAutoFocus, ...props }, ref) => (
  <DialogPrimitive.Portal>
    <DialogOverlay />
    <DialogPrimitive.Content
      ref={ref}
      {...returnFocus(onOpenAutoFocus, onCloseAutoFocus)}
      className={cn(
        "fixed inset-x-0 bottom-0 z-50 flex max-h-[85dvh] flex-col gap-4 overflow-y-auto overscroll-contain rounded-t-[24px] border-t border-border bg-sidebar p-6 pb-[max(env(safe-area-inset-bottom),1.5rem)] text-popover-foreground shadow-float data-[state=open]:animate-sheet-in data-[state=closed]:animate-sheet-out",
        "md:inset-y-0 md:left-auto md:right-0 md:h-full md:max-h-none md:w-[420px] md:max-w-full md:rounded-none md:border-l md:border-t-0 md:pb-6 md:pr-[max(env(safe-area-inset-right),1.5rem)] md:pt-[max(env(safe-area-inset-top),1.5rem)] md:duration-slow md:data-[state=open]:animate-in md:data-[state=closed]:animate-out md:data-[state=open]:slide-in-from-right md:data-[state=closed]:slide-out-to-right",
        className
      )}
      {...props}
    >
      <div aria-hidden="true" className="mx-auto -mt-3 h-1 w-9 shrink-0 rounded-full bg-border-strong md:hidden" />
      {children}
      <DialogPrimitive.Close className="absolute right-3 top-3 inline-flex size-9 items-center justify-center rounded-full text-muted-foreground hover:bg-well hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11 md:top-[max(env(safe-area-inset-top),0.75rem)]">
        <X aria-hidden="true" className="size-4" />
        <span className="sr-only">Close</span>
      </DialogPrimitive.Close>
    </DialogPrimitive.Content>
  </DialogPrimitive.Portal>
))
SheetContent.displayName = "SheetContent"

const SheetHeader = ({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn("flex flex-col gap-1.5 pr-8", className)} {...props} />
)
SheetHeader.displayName = "SheetHeader"

const SheetTitle = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Title>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Title>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Title
    ref={ref}
    className={cn("text-title font-semibold text-balance", className)}
    {...props}
  />
))
SheetTitle.displayName = "SheetTitle"

const SheetDescription = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Description>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Description>
>(({ className, ...props }, ref) => (
  <DialogPrimitive.Description
    ref={ref}
    className={cn("text-body text-muted-foreground text-pretty", className)}
    {...props}
  />
))
SheetDescription.displayName = "SheetDescription"

export {
  Sheet,
  SheetTrigger,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
}
