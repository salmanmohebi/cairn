import clsx from "clsx";
import { forwardRef, useId, type InputHTMLAttributes, type ReactNode } from "react";
import { controlClass, Field } from "./Field";

export type InputProps = InputHTMLAttributes<HTMLInputElement> & { label?: ReactNode; hint?: ReactNode; error?: ReactNode; wrapperClassName?: string };

/** <Input label="Name" value={v} onChange={e => setV(e.target.value)} /> */
export const Input = forwardRef<HTMLInputElement, InputProps>(function Input({ label, hint, error, className, wrapperClassName, id, ...rest }, ref) {
  const auto = useId();
  const inputId = id ?? auto;
  const input = <input ref={ref} id={inputId} className={clsx(controlClass, "h-9", error && "border-danger", className)} {...rest} />;
  if (!label && !hint && !error) return input;
  return (
    <Field label={label} hint={hint} error={error} htmlFor={inputId} className={wrapperClassName}>
      {input}
    </Field>
  );
});
