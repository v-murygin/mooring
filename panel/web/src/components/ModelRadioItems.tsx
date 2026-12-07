import {
  DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger,
} from '@/components/ui/dropdown-menu'
import { splitOlder } from '@/lib/agentModels'

/** A model menu's choices: the newest of each family, then the older versions folded into an
 *  "Older models" submenu, so a long catalog stays short. The picked model shows checked
 *  wherever it is. */
export function ModelRadioItems({ choices, value, onChange }: {
  choices: { value: string; label: string }[]
  value: string
  onChange: (value: string) => void
}) {
  const { current, older } = splitOlder(choices)
  return (
    <DropdownMenuRadioGroup value={value} onValueChange={onChange}>
      {current.map((m) => <DropdownMenuRadioItem key={m.value} value={m.value}>{m.label}</DropdownMenuRadioItem>)}
      {older.length > 0 && (
        <DropdownMenuSub>
          <DropdownMenuSubTrigger>{`Older models (${older.length})`}</DropdownMenuSubTrigger>
          <DropdownMenuSubContent className="max-h-80 overflow-y-auto">
            {/* A radio group of its own: Radix keeps the checked value per group. */}
            <DropdownMenuRadioGroup value={value} onValueChange={onChange}>
              {older.map((m) => <DropdownMenuRadioItem key={m.value} value={m.value}>{m.label}</DropdownMenuRadioItem>)}
            </DropdownMenuRadioGroup>
          </DropdownMenuSubContent>
        </DropdownMenuSub>
      )}
    </DropdownMenuRadioGroup>
  )
}
