import { ButtonLink } from "@/components/Button";
import { EmptyState } from "@/components/EmptyState";

export default function NotFoundPage() {
  return (
    <EmptyState title="Page not found" action={<ButtonLink to="/">Go home</ButtonLink>}>
      This page does not exist.
    </EmptyState>
  );
}
