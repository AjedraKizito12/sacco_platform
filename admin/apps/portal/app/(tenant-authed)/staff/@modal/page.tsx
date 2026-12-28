// Empties the slot on the list itself. Without it the add form stays open
// after moving from /new back to the list, because Next keeps a slot's last
// content when the new URL doesn't match it.
export default function NoModal() {
  return null;
}
