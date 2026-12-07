import { EMPTY, splitBlocks, type Table } from '../table'
import { RichText } from './RichText'

/**
 * Figma DataTable. 칸 글자는 RichText로 그대로 그린다 ([O1] → 근거 칩).
 * compact: 상세 근거 패널용. 좁은 폭에서 긴 문서 글자는 칸 안에서 줄바꿈한다.
 */
export function DataTable({ table, compact = false }: { table: Table; compact?: boolean }) {
  return (
    <figure className={`data-table ${compact ? 'is-compact' : ''}`}>
      {table.caption && <figcaption>{table.caption}</figcaption>}
      {/* 행이 많거나 화면이 좁으면 표 안에서 스크롤한다 */}
      <div className="table-scroll" tabIndex={0} role="region" aria-label={table.caption ?? '관측값 표'}>
        <table>
          <thead>
            <tr>
              {table.header.map((h, i) => (
                <th key={i} scope="col" className={`is-${table.align[i]}`}>
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j} className={`is-${table.align[j]} ${cell === EMPTY ? 'is-empty' : ''}`}>
                    <RichText text={cell} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  )
}

/** 답변 한 줄. 마크다운 표가 들어 있으면 표로, 아니면 지금처럼 문장으로 그린다. */
export function AnswerLine({ text }: { text: string }) {
  return (
    <>
      {splitBlocks(text).map((b, i) =>
        b.kind === 'table' ? (
          <DataTable key={i} table={b.table} />
        ) : (
          <p key={i} className="answer-line">
            <RichText text={b.text} />
          </p>
        ),
      )}
    </>
  )
}
