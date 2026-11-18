import clsx from "clsx";
import { forwardRef, useId, type ReactNode, type TextareaHTMLAttributes } from "react";
import { controlClass, Field } from "./Field";

export type TextareaProps = TextareaHTMLAttributes<HTMLTextAreaElement> & { label?: ReactNode; hint?: ReactNode; error?: ReactNode; wrapperClassName?: string };

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea({ label, hint, error, className, wrapperClassName, id, rows = 4, ...rest }, ref) {
  const auto = useId();
  const tid = id ?? auto;
  const el = <textarea ref={ref} id={tid} rows={rows} className={clsx(controlClass, "py-2 leading-relaxed", error && "border-danger", className)} {...rest} />;
  if (!label && !hint && !error) return el;
  return (
    <Field label={label} hint={hint} error={error} htmlFor={tid} className={wrapperClassName}>
      {el}
    </Field>
  );
});
