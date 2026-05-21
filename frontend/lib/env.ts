export const env = {
  apiUrl: process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:2024",
  ownerId: process.env.NEXT_PUBLIC_OWNER_ID ?? "me",
  assistantId: process.env.NEXT_PUBLIC_ASSISTANT_ID ?? "supervisor",
};
