import { screen, waitFor } from "@testing-library/react";
import { HttpResponse, http } from "msw";
import { describe, expect, it, vi } from "vitest";

import { buildTask } from "@/__tests__/factories";
import { server } from "@/__tests__/helpers/msw-server";
import { renderWithProviders } from "@/__tests__/helpers/render";

vi.mock("@/hooks/usePushNotifications", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/usePushNotifications")>()),
  usePushNotifications: () => ({
    permissionStatus: "prompt",
    requestPermission: vi.fn(),
    isSupported: true,
  }),
}));

import { PushPermissionPrompt } from "./PushPermissionPrompt";

const givenTasks = (count: number) => {
  const asked = vi.fn();
  server.use(
    http.get("/api/v1/me/tasks", () => {
      asked();
      const items = count ? [buildTask()] : [];
      return HttpResponse.json({ items, total_count: count, page: 1, page_size: 1 });
    })
  );
  return asked;
};

describe("PushPermissionPrompt", () => {
  it("waits until somebody has given the reader a task", async () => {
    const asked = givenTasks(0);
    const { queryClient } = renderWithProviders(<PushPermissionPrompt />);

    await waitFor(() => expect(asked).toHaveBeenCalled());
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    expect(screen.queryByText("Get told about new work")).not.toBeInTheDocument();
  });

  it("asks once a task is theirs", async () => {
    givenTasks(1);
    renderWithProviders(<PushPermissionPrompt />);

    expect(await screen.findByText("Get told about new work")).toBeInTheDocument();
  });
});
