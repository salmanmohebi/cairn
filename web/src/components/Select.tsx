import clsx from "clsx";
import { forwardRef, useId, type ReactNode, type SelectHTMLAttributes } from "react";
import { controlClass, Field } from "./Field";

export type SelectOption = { value: string; label: ReactNode };
export type SelectProps = Omit<SelectHTMLAttributes<HTMLSelectElement>, "children"> & {
  label?: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  wrapperClassName?: string;
  /** options as strings or {value, label} */
  options: Array<string | SelectOption>;
  /** adds a first empty option with this text, e.g. "Any status" */
  placeholder?: string;
};

export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  { label, hint, error, className, wrapperClassName, id, options, placeholder, ...rest },
  ref,
) {
  const auto = useId();
  const sid = id ?? auto;
  const el = (
    <select ref={ref} id={sid} className={clsx(controlClass, "h-9 pr-8", className)} {...rest}>
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {options.map((o) => {
        const opt = typeof o === "string" ? { value: o, label: o } : o;
        return (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        );
      })}
    </select>
  );
  if (!label && !hint && !error) return wrapperClassName ? <div className={wrapperClassName}>{el}</div> : el;
  return (
    <Field label={label} hint={hint} error={error} htmlFor={sid} className={wrapperClassName}>
      {el}
    </Field>
  );
});
