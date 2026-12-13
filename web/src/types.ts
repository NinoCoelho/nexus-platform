export type Me = {
  id: string;
  email: string;
  role: string;
  plan: string | null;
  quota: {
    unlimited?: boolean;
    consumed_usd?: number;
    allowance_usd?: number;
    week_gate_usd?: number;
    week_spent_usd?: number;
    resets_left?: number;
  };
};

export type SessionInfo = { id: string; title?: string };
export type Msg = { role: "user" | "assistant"; content: string };
