import { useMemo } from "react";
import { Globe } from "lucide-react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { countryOptions } from "@/lib/residence";

/** Country of residence picker: every country by name in the site's language, stored as its
 * ISO code. Typing the first letters jumps to the country. */
export function CountrySelect({
  id,
  value,
  onChange,
  placeholder = "Select your country",
}: {
  id?: string;
  value: string;
  onChange: (code: string) => void;
  placeholder?: string;
}) {
  const options = useMemo(() => countryOptions(), []);
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger id={id} className="pl-3">
        {/* a div, not a span: the trigger clamps its direct span children to one line */}
        <div className="flex items-center gap-2 min-w-0">
          <Globe className="h-4 w-4 shrink-0 text-muted-foreground" />
          <span className="truncate">
            <SelectValue placeholder={placeholder} />
          </span>
        </div>
      </SelectTrigger>
      <SelectContent className="max-h-72">
        {options.map((o) => (
          <SelectItem key={o.code} value={o.code}>
            {o.name}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
