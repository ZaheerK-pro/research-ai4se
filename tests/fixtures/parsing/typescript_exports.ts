export interface Contract {
  run(): void;
}

export class PublicService {}

export type PublicId = string;

export enum Color {
  Green,
}

export const createPublic = () => new PublicService();

export const { first: renamedValue, secondValue } = source;

export default function start() {}

const internalValue = 1;
export { internalValue as publicValue };
export { helper as publicHelper } from "./helpers";
export * from "./shared";
export * as helpers from "./helpers";
