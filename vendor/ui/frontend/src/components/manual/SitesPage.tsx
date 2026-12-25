import type { ReactNode } from 'react'
import {
  forecastNote,
  inFilter,
  MAP_CREDIT,
  needsCode,
  RIVERS,
  SITES,
  type ManualSite,
  type MapArea,
  type SiteFilter,
} from './data'
import { MovedMaps, SiteMap } from './SiteMap'
import { Marker, OutLink, Row, Segment, StackBar } from './parts'

const count = (test: (s: ManualSite) => boolean) => SITES.filter(test).length
const FORECAST = count((s) => s.forecast)
const BLOCKED = count((s) => s.blocked)

export type SitesView = 'map' | 'table'

interface Props {
  compact: boolean
  view: SitesView
  onView: (v: SitesView) => void
  site: ManualSite
  onSite: (s: ManualSite) => void
  filter: SiteFilter
  onFilter: (f: SiteFilter) => void
  area: MapArea
  onArea: (a: MapArea) => void
  onInsert: (s: ManualSite) => void
  next: ReactNode
}

export function SitesPage(p: Props) {
  const head = (
    <div className="manual-title-line">
      <h2>지점 {SITES.length}곳</h2>
      <Segment
        label="보기"
        value={p.view}
        options={[
          { value: 'map', label: '지도' },
          { value: 'table', label: '자료 표' },
        ]}
        onChange={p.onView}
      />
    </div>
  )
  return p.view === 'map' ? <MapView {...p} head={head} /> : <TableView compact={p.compact} head={head} next={p.next} />
}

function MapView({ compact, site, onSite, filter, onFilter, area, onArea, onInsert, next, head }: Props & { head: ReactNode }) {
  const filters = (
    <Segment
      label="지점 거르기"
      className="is-fill"
      value={filter}
      options={[
        { value: 'all', label: `전체 ${SITES.length}` },
        { value: 'forecast', label: <><Marker filled />예측 가능 {FORECAST}</> },
        { value: 'lookup', label: <><Marker filled={false} />조회만 {SITES.length - FORECAST}</> },
      ]}
      onChange={onFilter}
    />
  )
  const map = (
    <div className="manual-map-box">
      <SiteMap area={area} filter={filter} selected={site} compact={compact} onSelect={onSite} />
      <Segment
        label="수계"
        className="manual-map-areas is-fill"
        value={area}
        options={(['전국', ...RIVERS] as const).map((a) => ({ value: a, label: a }))}
        onChange={onArea}
      />
    </div>
  )
  const detail = (
    <div className="manual-site" aria-live="polite">
      <div className="manual-site-text">
        <p className="manual-site-name">
          <strong>{site.name}</strong>
          <span>
            {site.river}, {site.region}, 코드 {site.code}
          </span>
        </p>
        <p>{site.firstDate}부터 관측했습니다.</p>
        <p>{forecastNote(site)}</p>
        {needsCode(site) && <p>질문에는 지점 이름 대신 코드 {site.code}를 적어 주세요.</p>}
        <OutLink href={`https://www.openstreetmap.org/?mlat=${site.lat}&mlon=${site.lon}#map=15/${site.lat}/${site.lon}`}>
          온라인 지도에서 보기
        </OutLink>
      </div>
      <button type="button" className="manual-btn" onClick={() => onInsert(site)}>
        질문에 넣기
      </button>
    </div>
  )
  const credit = <p className="manual-credit">지도 자료: {MAP_CREDIT}</p>
  const list = <SiteList compact={compact} area={area} filter={filter} site={site} onSite={onSite} />

  if (compact)
    return (
      <>
        {head}
        {filters}
        {map}
        {detail}
        {list}
        {credit}
        {next}
      </>
    )
  return (
    <>
      <div className="manual-sites-head">
        {head}
        {filters}
      </div>
      <div className="manual-sites">
        <div>
          {map}
          <div className="manual-under-map">
            {credit}
            {next}
          </div>
        </div>
        <div>
          {detail}
          {list}
        </div>
      </div>
    </>
  )
}

function SiteList({ compact, area, filter, site, onSite }: Pick<Props, 'compact' | 'area' | 'filter' | 'site' | 'onSite'>) {
  const detailed = !compact && area !== '전국' // 웹 수계 확대: 코드·지역·관측 시작까지
  const groups = RIVERS.filter((r) => area === '전국' || r === area)
    .map((river) => ({ river, sites: SITES.filter((s) => s.river === river && inFilter(s, filter)) }))
    .filter((g) => g.sites.length > 0)
  if (groups.length === 0) return <p className="manual-lead">이 수계에는 해당하는 지점이 없습니다.</p>
  return (
    <div className="manual-list">
      {groups.map(({ river, sites }) => (
        <section key={river}>
          <h3 className={detailed ? 'manual-list-row is-head' : ''}>
            <span>
              {river} <small>{sites.length}곳</small>
            </span>
            {detailed && (
              <>
                <span>코드</span>
                <span>지역</span>
                <span>관측 시작</span>
              </>
            )}
          </h3>
          <ul
            className={detailed ? '' : 'manual-list-cols'}
            style={detailed ? undefined : { gridTemplateRows: `repeat(${Math.ceil(sites.length / (compact ? 2 : 3))}, auto)` }}
          >
            {sites.map((s) => (
              <li key={s.code}>
                <button
                  type="button"
                  className={`manual-list-item ${detailed ? 'manual-list-row' : ''} ${s === site ? 'is-active' : ''}`}
                  aria-pressed={s === site}
                  onClick={() => onSite(s)}
                >
                  <span className="manual-list-name">
                    <Marker filled={s.forecast} />
                    {s.name}
                  </span>
                  {detailed && (
                    <>
                      <span>{s.code}</span>
                      <span>{s.region}</span>
                      <span>{s.firstDate}</span>
                    </>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

const TYPE = { 상수원: count((s) => s.managementType === '상수원'), 보: count((s) => s.managementType === '보 관찰') }

function TableView({ head, next, compact }: { head: ReactNode; next: ReactNode; compact: boolean }) {
  return (
    <>
      <div className="manual-intro">
        {head}
        <p className="manual-lead">관측값은 38곳 모두 조회할 수 있고, 예측과 관리 유형은 지점마다 다릅니다.</p>
      </div>
      <div className="manual-rows">
        <Row title="예측과 시나리오">
          <StackBar
            items={[
              { label: '가능', count: FORECAST, tone: 'brand' },
              { label: '차단', count: BLOCKED, tone: 'blocked' },
              { label: '모델 없음', count: SITES.length - FORECAST - BLOCKED, tone: 'none' },
            ]}
          />
          <p>
            예측 모델은 21곳에 등록되어 있습니다. 이 중 3곳은 모델과 자료의 입력 항목이 달라 막혀 있습니다. 앱의 “지원
            지점”에는 이 21곳이 나옵니다.
          </p>
        </Row>
        <Row title="관리 유형">
          <StackBar
            items={[
              { label: '상수원', count: TYPE.상수원, tone: 'brand' },
              { label: '보 관찰', count: TYPE.보, tone: 'mid' },
              { label: '미등록', count: SITES.length - TYPE.상수원 - TYPE.보, tone: 'none' },
            ]}
          />
          <p>
            상수원은 경보제 상수원 구간, 보 관찰은 보의 조류관찰지점입니다. 보에서는 관찰지점에 맞는 대응을 확인하세요.
            유형이 없는 지점은 일반 관리 지침을 문서 기준으로 물어볼 수 있습니다.
          </p>
        </Row>
        <section className="manual-block">
          <h3>지점별 자료</h3>
          <p className="manual-sub">
            38곳의 주간 자료는 모두 2023년 12월 25일까지입니다. 세포수 최종일은 세포수 값이 마지막으로 기록된 날입니다.
          </p>
          <SiteTable />
        </section>
        <Row title="코드로 묻기">
          <p>
            “DCH_CD의 2012-04-09 유해남조류 세포수를 알려줘.”라고 입력하면 대청호 추동의 184 cells/mL를 조회합니다. 대소문자와
            밑줄까지 표에 적힌 그대로 쓰세요.
          </p>
        </Row>
        <Row title="헷갈리기 쉬운 지점">
          <p>
            강정·고령(GJGR)은 상수원 구간이고 예측할 수 있습니다. 강정고령보(GJGRB)는 보 관찰지점이고 예측이 막혀 있습니다.
            관측값은 두 곳 모두 조회할 수 있습니다.
          </p>
          <p>한강 이천(YC)과 강천보(GCB)는 모두 여주시에 있습니다. 원하는 지점의 코드를 넣으세요.</p>
        </Row>
        <section className="manual-block">
          <h3>채수 위치가 바뀐 낙동강 4곳</h3>
          <p>2025년 8월에 채수 위치를 조정했습니다. 이 매뉴얼의 지도는 2025년판 위치를 쓰므로, 과거 관측 당시의 위치와 다릅니다.</p>
          <OutLink href="https://www.mcee.go.kr/m/mob/board/read.do?boardId=1759590&boardMasterId=939&menuId=156">
            환경부 위치 조정 안내
          </OutLink>
          <p className="manual-moved-legend">
            <span><Marker filled={false} />2020년판 위치</span>
            <span><Marker filled />2025년판 위치</span>
          </p>
          <MovedMaps compact={compact} />
          <p className="manual-credit">지도 자료: {MAP_CREDIT}</p>
        </section>
      </div>
      {next}
    </>
  )
}

function SiteTable() {
  return (
    <table className="manual-table">
      <thead>
        <tr>
          {['지점', '코드', '지역', '관측 시작', '세포수 최종일', '예측', '관리 유형'].map((h) => (
            <th key={h} scope="col">{h}</th>
          ))}
        </tr>
      </thead>
      {RIVERS.map((river) => {
        const sites = SITES.filter((s) => s.river === river)
        return (
          <tbody key={river}>
            <tr className="is-group">
              <th colSpan={7} scope="rowgroup">{river} {sites.length}곳</th>
            </tr>
            {sites.map((s) => {
              const none = needsCode(s)
              return (
                <tr key={s.code} className={none ? 'is-none' : ''}>
                  <th scope="row"><Marker filled={s.forecast} />{s.name}</th>
                  <td className="is-code">{s.code}</td>
                  <td className="is-region">{s.region}</td>
                  <td className="is-first">{s.firstDate}</td>
                  <td className="is-last">{s.lastCellDate}</td>
                  <td className="is-forecast">
                    <span className="manual-compact-only">예측 </span>
                    {s.forecast ? '가능' : s.blocked ? '차단' : '모델 없음'}
                  </td>
                  <td className="is-type">
                    {none ? <><span className="manual-compact-only">유형 </span>미등록</> : s.managementType}
                  </td>
                </tr>
              )
            })}
          </tbody>
        )
      })}
    </table>
  )
}
