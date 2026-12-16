/** A list's rows, out of the object the API answers it as. */
export const itemsOf = <T>({ items }: { items: T[] }): T[] => items;
