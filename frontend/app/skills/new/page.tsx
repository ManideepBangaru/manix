import Link from "next/link";
import { SkillEditor } from "@/components/skill-form/SkillEditor";

export default function NewSkillPage() {
  return (
    <div className="rf-page">
      <div className="rf-page-head">
        <div>
          <div className="rf-breadcrumb-mini">
            <Link href="/skills">Skills</Link>
            <span className="sep">/</span>
            <span className="leaf">New skill</span>
          </div>
          <h1>New skill</h1>
          <div className="sub">A SKILL.md folder the supervisor can load on demand. Define the frontmatter and body, then save.</div>
        </div>
      </div>
      <SkillEditor />
    </div>
  );
}
