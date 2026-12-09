export type BilibiliCommentType = 'main' | 'reply';

export type CommentContentStatus = 'text' | 'empty' | 'rich_unsupported' | 'extract_failed';

export type CommentChangeKind = 'added' | 'updated';

/**
 * Internal representation. `element` is deliberately kept out of the
 * serializable view and must never be sent to the backend.
 */
export interface CollectedComment {
  type: BilibiliCommentType;
  text: string;
  author: string | null;
  commentId: string | null;
  parentCommentId: string | null;
  contentStatus: CommentContentStatus;
  collectedAt: number;
  element: Element;
}

export interface SerializableComment {
  type: BilibiliCommentType;
  text: string;
  author: string | null;
  commentId: string | null;
  parentCommentId: string | null;
  contentStatus: CommentContentStatus;
  collectedAt: number;
}

export interface CommentCollectedEvent {
  kind: CommentChangeKind;
  comment: CollectedComment;
}

export interface CommentExtractedFields {
  text: string;
  author: string | null;
  commentId: string | null;
  contentStatus: CommentContentStatus;
}

export function toSerializableComment(comment: CollectedComment): SerializableComment {
  return {
    type: comment.type,
    text: comment.text,
    author: comment.author,
    commentId: comment.commentId,
    parentCommentId: comment.parentCommentId,
    contentStatus: comment.contentStatus,
    collectedAt: comment.collectedAt,
  };
}
