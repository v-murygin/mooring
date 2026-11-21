import { cn } from "@/lib/utils"

// No shimmer: a still block in the well colour. A pulse would be the only
// continuous motion on a screen that is already waiting.
function Skeleton({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn("rounded-md bg-well", className)}
      {...props}
    />
  )
}

export { Skeleton }
