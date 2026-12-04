"use client";

import { QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { createQueryClient } from "@/api/client";
import { MockGate } from "./mock-gate";

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(createQueryClient);
  return (
    <MockGate>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    </MockGate>
  );
}
