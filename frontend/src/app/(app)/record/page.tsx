import type { Metadata } from "next";
import { RecordFlow } from "./record-flow";

export const metadata: Metadata = { title: "New recording · Stepwise" };

export default function RecordPage() {
  return <RecordFlow />;
}
