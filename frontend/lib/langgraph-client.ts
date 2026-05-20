import { Client } from "@langchain/langgraph-sdk";
import { env } from "./env";

/** Browser-side SDK client (used by useStream / useThreads). */
export function getClient(): Client {
  return new Client({
    apiUrl: env.apiUrl,
    defaultHeaders: { "X-Harness-User": env.ownerId },
  });
}
