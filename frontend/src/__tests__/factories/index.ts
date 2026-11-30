export { buildActivityEntry } from "./activity.factory";
export {
  buildCalendarEvent,
  buildCalendarEventSummary,
  resetCounter as resetCalendarEventCounter,
} from "./calendarEvent.factory";
export { ownerCan, readerCan, writerCan } from "./can";
export { buildCollection, buildCollectionFile } from "./collection.factory";
export {
  buildComment,
  buildReactionGroup,
  buildRecentActivityEntry,
  resetCounter as resetCommentCounter,
} from "./comment.factory";
export {
  buildBanner,
  buildCommunity,
  buildCommunityInviteStatus,
  communityCan,
  resetCounter as resetCommunityCounter,
} from "./community.factory";
export { buildContact } from "./contact.factory";
export { buildDataJob, resetCounter as resetDataJobCounter } from "./dataJob.factory";
export {
  buildContactGrant,
  buildIgnoredAccount,
  resetCounter as resetDmCounter,
} from "./dm.factory";
export { buildFileSummary, resetCounter as resetFileCounter } from "./file.factory";
export {
  buildForm,
  buildFormQuestion,
  buildFormResponse,
  buildFormSection,
  buildFormVersion,
  resetCounter as resetFormCounter,
} from "./form.factory";
export { buildIdea, buildIdeaStatus, resetCounter as resetIdeaCounter } from "./idea.factory";
export {
  buildInitiative,
  buildInitiativeDirectoryEntry,
  buildInitiativeJoinRequest,
  buildInitiativeMember,
  buildInitiativeRole,
  initiativeCan,
  resetCounter as resetInitiativeCounter,
} from "./initiative.factory";
export {
  buildMarketplaceListing,
  buildMarketplaceListingDetail,
  buildMarketplaceVersion,
  buildPluginCatalogEntry,
  buildProjectListingEnvelope,
  resetCounter as resetMarketplaceCounter,
} from "./marketplace.factory";
export {
  buildNotification,
  buildNotificationPlace,
  resetCounter as resetNotificationCounter,
} from "./notification.factory";
export { buildPage } from "./page.factory";
export { buildLexicalBody, buildPoll, buildPollOption, buildPost } from "./post.factory";
export {
  buildDefaultTaskStatuses,
  buildProject,
  buildProjectTaskStatus,
  resetCounter as resetProjectCounter,
} from "./project.factory";
export {
  buildPropertyDefinition,
  buildPropertyGroup,
  buildPropertyOption,
  buildPropertySummary,
  resetCounter as resetPropertyCounter,
} from "./properties";
export {
  buildRecentFileItem,
  buildRecentItem,
  buildRecentProjectItem,
  buildRecentWikiItem,
  resetRecentCounter,
} from "./recent.factory";
export { buildRevision, resetCounter as resetRevisionCounter } from "./revision.factory";
export {
  buildSearchHit,
  buildSearchResults,
  buildSearchSuggestion,
  buildTaggedEntity,
  resetCounter as resetSearchCounter,
} from "./search.factory";
export {
  buildShareRequest,
  buildShareStanding,
  resetCounter as resetShareRequestCounter,
} from "./shareRequest.factory";
export { buildTag, buildTagSummary, resetCounter as resetTagCounter } from "./tag.factory";
export {
  buildTask,
  buildTaskAssignee,
  buildTaskListResponse,
  resetCounter as resetTaskCounter,
  TASK_GROUPINGS,
} from "./task.factory";
export {
  buildDefaultTaskTypes,
  buildTaskType,
  resetCounter as resetTaskTypeCounter,
} from "./taskType.factory";
export { buildSavedLayoutSet, buildToolLayoutSet } from "./toolLayout.factory";
export {
  buildToolPlugin,
  buildToolRow,
  buildToolRowRead,
  resetCounter as resetToolPluginCounter,
  shelfDefinition,
  TOOL_PLUGIN_UID,
} from "./toolPlugin.factory";
export {
  buildOwnedDecoration,
  buildUser,
  buildUserCommunityMember,
  buildUserEmail,
  buildUserProfile,
  buildUserPublic,
  buildUserSummary,
  resetCounter as resetUserCounter,
} from "./user.factory";
export { buildWiki, buildWikiPage } from "./wiki.factory";

import { resetCounter as resetCalendarEventCounter } from "./calendarEvent.factory";
import { resetCounter as resetCollectionCounter } from "./collection.factory";
import { resetCounter as resetCommentCounter } from "./comment.factory";
import { resetCounter as resetCommunityCounter } from "./community.factory";
import { resetCounter as resetContactCounter } from "./contact.factory";
import { resetCounter as resetDataJobCounter } from "./dataJob.factory";
import { resetCounter as resetDmCounter } from "./dm.factory";
import { resetCounter as resetFileCounter } from "./file.factory";
import { resetCounter as resetFormCounter } from "./form.factory";
import { resetCounter as resetIdeaCounter } from "./idea.factory";
import { resetCounter as resetInitiativeCounter } from "./initiative.factory";
import { resetCounter as resetMarketplaceCounter } from "./marketplace.factory";
import { resetCounter as resetNotificationCounter } from "./notification.factory";
import { resetCounter as resetPostCounter } from "./post.factory";
import { resetCounter as resetProjectCounter } from "./project.factory";
import { resetCounter as resetPropertyCounter } from "./properties";
import { resetRecentCounter } from "./recent.factory";
import { resetCounter as resetRevisionCounter } from "./revision.factory";
import { resetCounter as resetSearchCounter } from "./search.factory";
import { resetCounter as resetShareRequestCounter } from "./shareRequest.factory";
import { resetCounter as resetTagCounter } from "./tag.factory";
import { resetCounter as resetTaskCounter } from "./task.factory";
import { resetCounter as resetTaskTypeCounter } from "./taskType.factory";
import { resetCounter as resetToolPluginCounter } from "./toolPlugin.factory";
import { resetCounter as resetTrashCounter } from "./trash.factory";
import { resetCounter as resetUserCounter } from "./user.factory";
import { resetCounter as resetWikiCounter } from "./wiki.factory";

/**
 * Resets all factory counters back to 0.
 * Call this in beforeEach() to ensure deterministic IDs across tests.
 */
export function resetFactories(): void {
  resetUserCounter();
  resetCommunityCounter();
  resetInitiativeCounter();
  resetProjectCounter();
  resetTaskCounter();
  resetTaskTypeCounter();
  resetTagCounter();
  resetFileCounter();
  resetDataJobCounter();
  resetCommentCounter();
  resetNotificationCounter();
  resetPropertyCounter();
  resetRecentCounter();
  resetMarketplaceCounter();
  resetSearchCounter();
  resetDmCounter();
  resetPostCounter();
  resetCollectionCounter();
  resetWikiCounter();
  resetContactCounter();
  resetFormCounter();
  resetCalendarEventCounter();
  resetShareRequestCounter();
  resetTrashCounter();
  resetIdeaCounter();
  resetToolPluginCounter();
  resetRevisionCounter();
}
