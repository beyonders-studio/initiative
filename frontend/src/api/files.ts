/**
 * A file made from an upload, as the Files dialog makes one and the upload
 * queue many. Kept out of the files hooks: signing out empties the queue, so
 * the session imports it, and those hooks import the session.
 */

import { uploadFile } from "@/api/generated/files/files";
import type { FileRead, ResourceGrantSchema } from "@/api/generated/initiativeAPI.schemas";
import { type ResumableOptions, uploadInPieces } from "@/lib/resumableUpload";

export type UploadFileInput = {
  file: Blob;
  name: string;
  initiative_id: number;
  /** The folder it goes in; left out, none. */
  folder_id?: number;
  /** Who it is shared with besides its owner; left out, the initiative's
   *  members may read it. */
  grants?: ResourceGrantSchema[];
} & ResumableOptions;

/**
 * Make a file from an upload: its bytes in resumable pieces, then the file,
 * in its folder, with its sharing. The one way a file is uploaded, for one
 * file or many. A name already taken in its folder comes back numbered.
 */
export const uploadOne = (
  communityId: number,
  { file, name, initiative_id, folder_id, grants, ...sending }: UploadFileInput
): Promise<FileRead> =>
  uploadInPieces(
    communityId,
    file,
    file instanceof File ? file.name : name,
    { purpose: "file", initiativeId: initiative_id },
    (upload_id) =>
      uploadFile(communityId, {
        name,
        initiative_id,
        folder_id,
        upload_id,
        ...(grants ? { grants: JSON.stringify(grants) } : {}),
      }),
    sending
  );
