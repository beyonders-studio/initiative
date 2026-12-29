import {
  AlignLeft,
  Badge,
  Banknote,
  Braces,
  CalendarClock,
  CalendarDays,
  CircleCheck,
  Gauge,
  Hash,
  Link2,
  Link as LinkIcon,
  List,
  ListChecks,
  type LucideIcon,
  Paperclip,
  Signature,
  Tally5,
  User,
} from "lucide-react";

import { PropertyType } from "@/api/generated/initiativeAPI.schemas";

export const PROPERTY_TYPE_ICONS: Record<PropertyType, LucideIcon> = {
  [PropertyType.text]: AlignLeft,
  [PropertyType.number]: Hash,
  [PropertyType.checkbox]: CircleCheck,
  [PropertyType.date]: CalendarDays,
  [PropertyType.datetime]: CalendarClock,
  [PropertyType.url]: LinkIcon,
  [PropertyType.select]: List,
  [PropertyType.multi_select]: ListChecks,
  [PropertyType.user_reference]: User,
  [PropertyType.currency]: Banknote,
  [PropertyType.scale]: Gauge,
  [PropertyType.counter]: Tally5,
  [PropertyType.file]: Paperclip,
  [PropertyType.signature]: Signature,
  [PropertyType.link]: Link2,
  [PropertyType.badge]: Badge,
  [PropertyType.json]: Braces,
};

export const iconForPropertyType = (type: PropertyType): LucideIcon =>
  PROPERTY_TYPE_ICONS[type] ?? AlignLeft;
