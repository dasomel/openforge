# 포트폴리오 위키

[English](README.md)

`openforge ontology export`가 포트폴리오 온톨로지에서 생성한 Markdown 페이지입니다. [index.md](index.md)에서 시작해 질문에 필요한 페이지만 엽니다. `portfolio/`와 `ontology/`의 JSON이 여전히 원본입니다. [위키 내보내기](../docs/ontology-ko.md#위키-내보내기)(D43)를 참고하세요.

- `projects/`, `capabilities/`, `relations/`, `concepts/`: 항목마다 한 페이지.
- **사실 블록**: 생성됩니다. 손으로 고치지 않으며 다음 내보내기가 덮어씁니다.
- **설명 블록**: `## Narrative` 아래의 자유 글이며 모든 내보내기가 그대로 둡니다. 일반 Pull Request로 고칩니다. `> **Draft (proposed):**`로 시작하는 블록은 [온톨로지 리서치 워크플로](../docs/ontology-research-ko.md#위키-설명-초안)가 쓴 검토 전 초안입니다. 근거와 대조해 맞으면 그 줄을 지우세요. 지우지 않으면 다음 실행이 바꿉니다.
- **최신성**: 초안이 14일 넘게 기다리거나, 검토된 설명 뒤에 사실이 바뀌거나, 검토된 설명이 180일 동안 그대로이면 CI가 실패 없이 경고합니다. 설명 블록 안을 조금이라도 고치면 경고가 사라집니다. [위키 최신성](../docs/ontology-ko.md#위키-최신성)을 참고하세요.

`portfolio/`나 `ontology/`를 바꾸는 변경에서는 같은 변경 안에서 위키를 다시 생성합니다.

```sh
cargo run --locked -q -- ontology export
```

CI는 `ontology export --check`를 실행해 바뀔 페이지나 대응 항목이 없는 페이지가 있으면 실패합니다. stale 페이지는 손으로 지웁니다. 내보내기는 파일을 지우지 않습니다.
