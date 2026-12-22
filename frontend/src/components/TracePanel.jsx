import { Panel } from './ui.jsx';

export default function TracePanel({ events, historical }) {
  return (
    <Panel
      eyebrow="05 · Trace"
      title={historical ? 'Saved transport timeline' : 'Transport timeline'}
      subtitle="Captured method, endpoint, upstream status and response handling. No request bodies or authorization headers."
    >
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Method</th>
              <th scope="col">Endpoint</th>
              <th scope="col">HTTP</th>
              <th scope="col">Action</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event, index) => (
              <tr key={`${event.seq}-${index}`}>
                <td>{event.seq}</td>
                <td>
                  <span className="method">{event.method}</span>
                </td>
                <td className="mono">{event.path}</td>
                <td>{event.upstream_status ?? '—'}</td>
                <td className={event.action === 'withheld_2xx' ? 'warning-text' : ''}>
                  {event.action}
                </td>
              </tr>
            ))}
            {!events.length && (
              <tr>
                <td colSpan="5" className="empty">
                  No recorded traffic.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
