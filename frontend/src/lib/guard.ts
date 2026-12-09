

export const DISCARD_MESSAGE = "Изменения не сохранены. Сменить точку или дату?";


export function allowContextChange(
  dirty: boolean,
  confirm: (message: string) => boolean,
): boolean {
  if (!dirty) return true;
  return confirm(DISCARD_MESSAGE);
}
