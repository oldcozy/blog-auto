import { SHORTFORM_LIMITS } from "@/lib/api";

/** 적은 주제가 제목 글자 수를 넘으면(제목은 앞부분만 쓴다) 누르기 전에 알린다(이슈 #198). */
export function LongTopic({ topic }: { topic: string }) {
  if (topic.trim().length <= SHORTFORM_LIMITS.titleMax) return null;
  return (
    <p className="hint" role="status" style={{ margin: "4px 0 0" }}>
      주제는 모두 쓰고, 제목에는 앞 {SHORTFORM_LIMITS.titleMax}자만 들어가요. 대본이 나온 뒤 제목을 고칠 수 있어요.
    </p>
  );
}
