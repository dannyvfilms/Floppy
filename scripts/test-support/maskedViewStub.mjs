// Test-only stand-in for the native masked view: draws its children unmasked.
export default function MaskedView({ children }) {
  return children;
}
